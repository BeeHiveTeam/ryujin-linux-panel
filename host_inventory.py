"""Passive Linux inventory. Only cached udev data and sysfs attributes are read."""
import json
import re
from pathlib import Path

SYS = Path('/sys')
UDEV_DMI = Path('/run/udev/data/+dmi:id')
CATALOG = json.loads(Path(__file__).with_name('hardware_catalog.json').read_text(encoding='utf-8'))
KERNEL_COOLERS = {'rog_ryujin', 'nzxt_kraken2', 'nzxt_kraken3'}
COOLER_DESCRIPTION = re.compile(r'\b(?:liquid cool(?:er|ing)|water cool(?:er|ing)|aio cooler|kraken [xz]\d+|rog ryujin)\b', re.I)
DIMM = re.compile(r'(?:E:)?MEMORY_DEVICE_(\d{1,3})_(\w+)=(.*)')
METRIC = re.compile(r'(temp|fan)(\d{1,3})_input')


def read_text(path, limit=256):
    try:
        with path.open(encoding='utf-8', errors='replace') as stream:
            return stream.read(limit).strip()
    except OSError:
        return ''


def number(text):
    try:
        return int(text)
    except ValueError:
        return None


def memory_modules(database=UDEV_DMI):
    slots = {}
    for line in read_text(database, 1024 * 1024).splitlines():
        match = DIMM.fullmatch(line)
        if match:
            slot, field, value = match.groups()
            slots.setdefault(int(slot), {})[field] = value.strip()
    modules = []
    for index, slot in sorted(slots.items()):
        size = number(slot.get('SIZE', ''))
        if slot.get('PRESENT') == '0' or not (slot.get('PRESENT') == '1' or size and size > 0):
            continue
        modules.append({
            'slot': index, 'location': ' · '.join(filter(None, (slot.get('BANK_LOCATOR'), slot.get('LOCATOR')))),
            'vendor': slot.get('MANUFACTURER', ''), 'part': slot.get('PART_NUMBER', ''),
            'type': slot.get('TYPE', ''), 'bytes': size, 'mt_s': number(slot.get('CONFIGURED_SPEED_MTS', '')),
        })
    return modules


def usb_devices(sys_root=SYS):
    devices = {}
    for node in sorted((sys_root / 'bus/usb/devices').glob('*')):
        vid, pid = (read_text(node / key).lower() for key in ('idVendor', 'idProduct'))
        if re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{4}', vid + ':' + pid):
            devices[node.resolve()] = {'id': vid + ':' + pid, 'port': node.name,
                                       'product': read_text(node / 'product')}
    return devices


def cooler_channels(nodes):
    sensors, speed_channels = [], 0
    for node in nodes:
        for path in sorted(node.glob('*_input')):
            match = METRIC.fullmatch(path.name)
            if not match:
                continue
            kind, index = match.groups()
            value = number(read_text(path))
            label = read_text(node / f'{kind}{index}_label') or f'{kind}{index}'
            if value is not None and kind == 'temp':
                value /= 1000
            sensors.append({'label': label, 'value': value, 'unit': '°C' if kind == 'temp' else 'rpm'})
        # Existence only. The value of a control attribute is never accessed.
        speed_channels += sum(bool(re.fullmatch(r'pwm\d+', p.name)) for p in node.glob('pwm*'))
    return sensors, speed_channels


def cooling_inventory(sys_root, usb):
    by_usb = {}
    for node in sorted((sys_root / 'class/hwmon').glob('hwmon*')):
        parent = (node / 'device').resolve()
        owner = next((p for p in (parent, *parent.parents) if p in usb), None)
        if owner is not None:
            by_usb.setdefault(owner, []).append(node)
    coolers = []
    for physical, device in usb.items():
        nodes = by_usb.get(physical, [])
        drivers = sorted({name for node in nodes if (name := read_text(node / 'name'))})
        profile = CATALOG['cooler_usb'].get(device['id'])
        if profile:
            name, *caps = profile
            evidence = 'usb_id'
        elif KERNEL_COOLERS.intersection(drivers) or COOLER_DESCRIPTION.search(device['product']):
            name, caps = device['product'] or 'USB cooler', []
            evidence = 'kernel' if KERNEL_COOLERS.intersection(drivers) else 'usb_description'
        else:
            continue
        sensors, speed_channels = cooler_channels(nodes)
        coolers.append({**device, 'name': name, 'evidence': evidence, 'features': caps,
                        'drivers': drivers, 'sensors': sensors, 'pwm_channels': speed_channels})
    return coolers


def read_host(sys_root=SYS, database=UDEV_DMI):
    dmi = sys_root / 'class/dmi/id'
    board = {k: read_text(dmi / ('board_' + k)) for k in ('vendor', 'name', 'version')}
    return {'board': board, 'memory': memory_modules(database),
            'coolers': cooling_inventory(sys_root, usb_devices(sys_root))}
