"""Prepare the dedicated OpenRGB instance from local hardware identities."""
import argparse
import fnmatch
import json
import os
import re
import tempfile
from pathlib import Path

from host_inventory import CATALOG, SYS, memory_modules, read_text, usb_devices

BASE = Path(__file__).parent / 'deploy/OpenRGB-1.1.json'
# Pinned OpenRGB DRAM detectors that verify JEDEC manufacturer and memory type.
SPD_DETECTORS = {'Kingston Fury DDR4 DRAM', 'Kingston Fury DDR5 DRAM', 'HyperX DRAM',
                 'Patriot Viper', 'Patriot Viper Steel', 'Corsair Vengeance RGB DRAM',
                 'T-Force Xtreem DDR4 DRAM'}
# Other OpenRGB detectors probe the bus directly. Enable only on a matching host.
RAM_DETECTORS = {
    'corsair': 'Corsair DRAM', 'crucial': 'Crucial Ballistix', 'ballistix': 'Crucial Ballistix',
    'gigabyte': 'Gigabyte RGB Fusion 2 DRAM', 'gskill': 'ENE SMBus DRAM',
    'xpg': 'ENE SMBus DRAM', 'adata': 'ENE SMBus DRAM',
}
SMBUS_BOARDS = {'asustek': ('ASUS Aura SMBus Motherboard',), 'asrock': ('ASRock Motherboard SMBus Controllers',),
                'gigabyte': ('Gigabyte RGB Fusion', 'Gigabyte RGB Fusion 2 SMBus'),
                'evga': ('EVGA Motherboard SMBus Controllers',)}
MEMORY_BUSES = (('piix4_smbus', 'SMBus PIIX4 adapter port 0 at *'),
                ('i801_smbus', 'SMBus I801 adapter at *'))


def memory_buses(sys_root):
    eligible = []
    for node in sorted((sys_root / 'class/i2c-dev').glob('i2c-*')):
        adapter = read_text(node / 'name')
        drivers = {(p / 'driver').resolve().name for p in node.resolve().parents if (p / 'driver').is_symlink()}
        if any(driver in drivers and fnmatch.fnmatchcase(adapter, pattern) for driver, pattern in MEMORY_BUSES):
            eligible.append(node)
    return eligible


def detected_names(usb_ids, dimms, board_vendor, has_bus):
    names = {name for usb in usb_ids for name in CATALOG['board_usb'].get(usb, ())}
    if not has_bus:
        return names
    if not names:
        for vendor, detectors in SMBUS_BOARDS.items():
            if vendor in board_vendor.casefold():
                names.update(detectors)
    names.update(SPD_DETECTORS)
    for dimm in dimms:
        maker = re.sub(r'[^a-z0-9]', '', dimm['vendor'].casefold())
        for vendor, detector in RAM_DETECTORS.items():
            if vendor in maker:
                names.add(detector)
    return names


def prepare(destination):
    config = json.loads(BASE.read_text(encoding='utf-8'))
    registry = config['Detectors']['detectors']
    names = detected_names((dev['id'] for dev in usb_devices().values()), memory_modules(),
                           read_text(SYS / 'class/dmi/id/board_vendor'), bool(memory_buses(SYS)))
    if not names.issubset(registry):
        raise ValueError('Detector missing from pinned OpenRGB registry')
    config['Detectors']['detectors'] = {name: name in names for name in registry}
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=destination.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(config, stream)
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def access_rules(group):
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*', group):
        raise ValueError('Invalid udev group')
    access = f'GROUP:="{group}", MODE:="0660"'
    for usb in sorted(CATALOG['board_usb']):
        vid, pid = usb.split(':')
        yield f'SUBSYSTEM=="hidraw", ATTRS{{idVendor}}=="{vid}", ATTRS{{idProduct}}=="{pid}", {access}'
    for driver, pattern in MEMORY_BUSES:
        yield f'SUBSYSTEM=="i2c-dev", KERNEL=="i2c-*", DRIVERS=="{driver}", ATTR{{name}}=="{pattern}", {access}'


def access_nodes(sys_root):
    for node in sorted((sys_root / 'class/hidraw').glob('hidraw*')):
        event = read_text(node / 'device/uevent', 8192)
        match = re.search(r'^HID_ID=0003:0000([0-9A-Fa-f]{4}):0000([0-9A-Fa-f]{4})$', event, re.M)
        if match and ':'.join(match.groups()).lower() in CATALOG['board_usb']:
            yield node
    yield from memory_buses(sys_root)


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    commands = args.add_subparsers(dest='command', required=True)
    commands.add_parser('prepare').add_argument('destination', type=Path)
    commands.add_parser('rules').add_argument('group')
    commands.add_parser('nodes')
    opts = args.parse_args()
    if opts.command == 'prepare':
        prepare(opts.destination)
    elif opts.command == 'rules':
        for rule in access_rules(opts.group):
            print(rule)
    else:
        for node in access_nodes(SYS):
            print(node)
