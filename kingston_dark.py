"""Reapply black to the two known Kingston Fury DDR5 DIMMs when OpenRGB starts."""
import sys
import time

import openrgb_inventory as rgb


MODEL = 'Kingston Fury DDR5 DRAM'
SLOTS = ('Fury Slot 1', 'Fury Slot 2')
BLACK = '#000000'


def get_memory():
    matches = [d for d in rgb.read_inventory() if d['type'] == 'memory' and d['name'] == MODEL]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError('Ambiguous Kingston memory controller')
    device = matches[0]
    zones = {z['name']: z for z in device['zones']}
    if (len(device['zones']) != len(SLOTS) or set(zones) != set(SLOTS)
            or any(zones[s]['leds'] != 12 or not zones[s].get('target') for s in SLOTS)
            or zones[SLOTS[0]]['target'] == zones[SLOTS[1]]['target']):
        return None  # The SDK can still be enumerating the DIMMs.
    return device['direct'], zones


def wait_for_memory(timeout=60):
    end = time.monotonic() + timeout
    while True:
        try:
            memory = get_memory()
        except (OSError, rgb.ZoneConflict):
            memory = None  # Only inventory is retried during SDK startup.
        if memory is not None:
            return memory
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Two supported Kingston DIMMs did not appear in OpenRGB')
        time.sleep(min(1.0, remaining))


def apply():
    direct, zones = wait_for_memory()
    if not direct:
        rgb.change_zone(zones[SLOTS[0]]['target'], None)
    # The SDK can report zeros while the DIMMs are showing the factory effect.
    # Explicitly send black even if the cached color is already black.
    for slot in SLOTS:
        rgb.change_zone(zones[slot]['target'], BLACK)
    verified = get_memory()
    if verified is None or not verified[0]:
        raise ValueError('Memory controller changed before verification')
    current = verified[1]
    for slot in SLOTS:
        if current[slot]['target'] != zones[slot]['target'] or current[slot]['color'] != BLACK:
            raise ValueError(f'OpenRGB did not confirm black for {slot}')
    print('Kingston Fury DDR5: both 12-LED DIMM zones set; SDK readback #000000', flush=True)


if __name__ == '__main__':
    try:
        apply()
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
