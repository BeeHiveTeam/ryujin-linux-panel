"""Rebuild offline discovery tables from OpenRGB release_1.1 and liquidctl 1.16.0.

Usage: python tools/build_hardware_catalog.py OPENRGB_SOURCE.tar.gz LIQUIDCTL.whl
Only registration data is read. No upstream code is executed.
"""
import ast
import hashlib
import json
import re
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD_DETECTORS = {
    "DetectAsusAuraUSBMotherboards", "DetectAsusAuraUSBAddressable",
    "DetectPolychromeUSBControllers", "DetectGigabyteRGBFusion2USBControllers",
    "DetectMSIMotherboardControllers", "DetectHPOmen30LController",
    "DetectJGINYUEInternalUSBController", "DetectJGINYUEInternalUSBV2Controller",
    "DetectNZXTHue2Motherboard",
}
# An identifier matches a USB controller. Some identifiers cover multiple retail models.
# Capabilities below are documented family features, separate from live hwmon channels.
FAMILIES = {
    "AsusRyujin": ("speed", "display"),
    "AsusRyuo": ("speed", "display"),
    "Modern690Lc": (),  # Shared ID across incompatible Asetek 690LC variants.
    "Hydro690Lc": ("speed", "lighting"),
    "HydroPro": ("speed", "lighting"),
    "Coolit": ("speed",),
    "HydroPlatinum": ("speed", "lighting"),
    "Kraken2": ("speed", "lighting"),
    "KrakenX3": ("speed", "lighting"),
    "KrakenZ3": ("speed", "display", "screen_driver"),
    "GA2LCD": ("speed", "lighting", "display"),
    "MpgCooler": ("speed", "lighting", "display"),
}


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected release archive: {path.name}")


def board_table(source):
    with (ROOT / 'deploy/OpenRGB-1.1.json').open(encoding='utf-8') as f:
        registry = json.load(f)['Detectors']['detectors']
    boards = {}
    with tarfile.open(source) as archive:
        for item in archive:
            if not item.name.endswith("Detect.cpp"):
                continue
            code = archive.extractfile(item).read().decode(errors="replace")
            if item.name.endswith('/MSIMotherboardControllerDetect.cpp'):
                header = item.name.rsplit('/', 1)[0] + '/MSIMotherboardCommon.h'
                code += '\n' + archive.extractfile(header).read().decode()
            code = re.sub(r"/\*.*?\*/|//[^\n]*", "", code, flags=re.S)
            constants = dict(
                re.findall(r'^[ \t]*#define[ \t]+(\w+)[ \t]+("[^"\n]*"|0[xX][\da-fA-F]+)', code, re.M))
            for args in re.findall(r'^\s*REGISTER_HID_DETECTOR(?:_(?:I|P|PU|IP|IPU))?\s*\(([^)]+)\)', code, re.M):
                args = [value.strip() for value in args.split(',')]
                if len(args) < 4 or args[1] not in BOARD_DETECTORS:
                    continue
                name, _, vid, pid, *_ = args
                name = constants.get(name, name).strip('"')
                if name not in registry or name == "ASRock Deskmini Addressable LED Strip":
                    continue
                usb = ':'.join(f'{int(constants.get(v, v), 0):04x}' for v in (vid, pid))
                detectors = boards.setdefault(usb, [])
                if name not in detectors:
                    detectors.append(name)
    return boards


def cooler_table(wheel):
    coolers = {}
    with zipfile.ZipFile(wheel) as archive:
        for path in archive.namelist():
            if not re.fullmatch(r'liquidctl/driver/\w+\.py', path):
                continue
            for cls in ast.parse(archive.read(path)).body:
                if not isinstance(cls, ast.ClassDef) or cls.name not in FAMILIES:
                    continue
                for stmt in cls.body:
                    if not isinstance(stmt, ast.Assign) or ast.unparse(stmt.targets[0]) != '_MATCHES':
                        continue
                    for row in stmt.value.elts:
                        vendor, product, name = (ast.literal_eval(x) for x in row.elts[:3])
                        usb = f'{vendor:04x}:{product:04x}'
                        caps = FAMILIES[cls.name]
                        if 'Suspected' in name:
                            continue
                        if usb == '2433:b200':
                            name = 'Asetek 690LC'
                        if usb == '0b05:1988':
                            name = 'ASUS ROG Ryujin II'
                        if usb == '1e71:1715':  # M22 exposes lighting only.
                            caps = ('lighting',)
                        if '(broken)' in name:
                            name, caps = name.replace(' (broken)', ''), ('display',)
                        coolers[usb] = [name, *caps]
    return coolers


if __name__ == '__main__':
    source, wheel = map(Path, sys.argv[1:])
    verify(source, '92839b6703e2ff1355adb374dfc92666489fcbe3ac2ed721fa6f0ef1e44845c1')
    verify(wheel, '9bc686c06ef8029cb7e15d2857a509704907a2722f2d18edf1d046aa4b1ba5a9')
    boards, coolers = board_table(source), cooler_table(wheel)
    if not boards or not coolers or boards.keys() & coolers.keys():
        raise ValueError('Missing or overlapping device categories')
    with (ROOT / 'hardware_catalog.json').open('w', encoding='utf-8', newline='\n') as out:
        for index, (category, table) in enumerate((('board_usb', boards), ('cooler_usb', coolers))):
            out.write(('{\n' if index == 0 else ',\n') + f'  "{category}": {{\n')
            out.write(',\n'.join('    ' + json.dumps(k) + ': ' + json.dumps(table[k]) for k in sorted(table)))
            out.write('\n  }')
        out.write('\n}\n')
