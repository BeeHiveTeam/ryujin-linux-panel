"""One-shot diagnostic: only EC82 firmware and Aura ECB0 config queries.
No screen, colour, cooling, firmware update, reset, detach or bulk commands.
Run manually with sudo; never installs permissions or changes panel configuration.
"""
import json
import os
import select
import stat
import time
from pathlib import Path

from hardware import AURA_ID, LCD_ID, hid_device
from protocol import validate_packet
from telemetry import sensors
from device_profiles import decode_firmware


def query(fd, device_id, opcode):
    packet = validate_packet(device_id, bytes((0xec, opcode)), queries_only=True)
    if os.write(fd, packet) != 65:
        raise OSError('Short report write')
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if not select.select([fd], [], [], max(0, deadline-time.monotonic()))[0]:
            break
        try:
            reply = os.read(fd, 65)
        except BlockingIOError:
            continue
        if len(reply) >= 2 and reply[:2] == bytes((0xec, opcode & 0x7f)):
            return reply
    raise OSError('Query response timeout; no retry or reset performed')


def inspect_device(device_id):
    node = hid_device(device_id)
    if node is None:
        raise OSError('Device not found')
    fd = os.open(node, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISCHR(info.st_mode):
            raise OSError('Not a character device')
        identity = Path(f'/sys/dev/char/{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}/device/uevent')
        if device_id not in identity.read_text().splitlines():
            raise OSError('Identity changed; refusing query')
        firmware = query(fd, device_id, 0x82)
        if len(firmware) < 18:
            raise OSError('Short firmware response')
        result = {'device_id': device_id, 'firmware_hex': firmware.hex(),
                  'firmware_text': decode_firmware(device_id, firmware)}
        if device_id == AURA_ID:
            config = query(fd, device_id, 0xb0)
            if len(config) < 64:
                raise OSError('Short configuration response')
            table = config[4:64]
            result.update(config_hex=table.hex(), total_leds=table[0x1b],
                          rgb_headers=table[0x1d], argb_headers=table[2])
        return result
    finally:
        os.close(fd)


def main():
    report = {'before': sensors(), 'devices': []}
    for device_id in (AURA_ID, LCD_ID):
        try:
            report['devices'].append(inspect_device(device_id))
        except (OSError, ValueError) as error:
            report['devices'].append({'device_id': device_id, 'error': str(error)})
    report['after'] = sensors()
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
