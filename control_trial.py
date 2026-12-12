"""Manual, one-shot trial. Dry run by default; panel remains write-blocked.
No cooling, reset, firmware, bulk uploads, startup replay or permanent permissions.
"""
import argparse
import json
import math
import os
import select
import stat
import time
from pathlib import Path

from hardware import AURA_ID, LCD_ID, hid_device
from probe_devices import query
from device_profiles import build_plan, verify_profile, validate_trial_packet
from telemetry import sensors


def check_cooling(reading):
    # Fail closed if essential telemetry is missing; these are trial stop limits,
    # not manufacturer operating limits or an autonomous cooling controller.
    if not all(type(reading.get(k)) in (int, float) and math.isfinite(reading[k]) and reading[k] > 0
               for k in ('cpu', 'liquid', 'pump')):
        raise ValueError('Essential telemetry unavailable')
    if reading['pump'] <= 0 or reading['liquid'] >= 45 or reading['cpu'] >= 85:
        raise ValueError('Trial refused by telemetry limits')


def send_trial(fd, device_id, packet):
    report = validate_trial_packet(device_id, packet)
    if os.write(fd, report) != 65:
        raise OSError('Short write; stopping without retry')
    if device_id == AURA_ID:
        return 'transport-write-only'  # OpenRGB does not require an effect ACK.
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if not select.select([fd], [], [], max(0, deadline-time.monotonic()))[0]:
            break
        try:
            reply = os.read(fd, 65)
        except BlockingIOError:
            continue
        if len(reply) == 65 and reply[:2] == bytes((0xec, packet[1] & 0x7f)):
            return 'matching-ack-not-visual-verification'
    raise OSError('No LCD acknowledgment; stopping without retry/reset')


def apply_plan(action, color):
    import fcntl  # Linux only; dry run and tests remain portable.
    device_id, packets = build_plan(action, color)
    for packet in packets:
        validate_trial_packet(device_id, packet)
    before = sensors()
    check_cooling(before)
    node = hid_device(device_id)
    if node is None:
        raise OSError('USB device not found')
    fd = os.open(node, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    completed = []
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        st = os.fstat(fd)
        identity = Path(f'/sys/dev/char/{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}/device/uevent')
        if not stat.S_ISCHR(st.st_mode) or device_id not in identity.read_text().splitlines():
            raise OSError('Device identity changed')
        firmware = query(fd, device_id, 0x82)
        config = query(fd, device_id, 0xb0) if device_id == AURA_ID else None
        verified = verify_profile(device_id, firmware, config)
        for packet in packets:
            check_cooling(sensors())
            completed.append(send_trial(fd, device_id, packet))
        time.sleep(2)
        after = sensors()
        check_cooling(after)
        return {'firmware': verified, 'before': before, 'after': after,
                'results': completed, 'physical_display_verified': False}
    except (OSError, ValueError) as error:
        raise RuntimeError(f'{error}; completed packets: {len(completed)}. No automatic rollback: original display state unknown.') from error
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('lcd-animation-1', 'aura-off', 'aura-color'))
    parser.add_argument('--color', default='202020')
    parser.add_argument('--apply', action='store_true', help='Explicit one-shot hardware trial')
    args = parser.parse_args()
    try:
        device_id, packets = build_plan(args.action, args.color)
        if args.apply:
            result = apply_plan(args.action, args.color)
        else:
            result = {'dry_run': True, 'device_id': device_id,
                      'packets': [validate_trial_packet(device_id, p).hex() for p in packets]}
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, RuntimeError) as error:
        print(json.dumps({'error': str(error)}))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
