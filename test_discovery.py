import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import host_inventory as host
import rgb_discovery as rgb


def files(directory, entries):
    directory.mkdir(parents=True, exist_ok=True)
    for name, value in entries.items():
        (directory / name).write_text(value, encoding='utf-8')
    return directory


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = self.root / 'udev-dmi'
        (self.root / 'bus/usb/devices').mkdir(parents=True)

    def usb(self, port, usb, product, driver=None, channels=None):
        vid, pid = usb.split(':')
        node = files(self.root / 'devices' / port, {'idVendor': vid, 'idProduct': pid, 'product': product})
        (self.root / 'bus/usb/devices' / port).symlink_to(node, target_is_directory=True)
        if driver:
            owner = node / (port + ':1.0') / 'hid-device'
            hw = files(owner / 'hwmon' / 'sensor', {'name': driver, **(channels or {})})
            hw.joinpath('device').symlink_to(owner, target_is_directory=True)
            parent = self.root / 'class/hwmon'
            parent.mkdir(exist_ok=True, parents=True)
            (parent / ('hwmon' + str(len(list(parent.iterdir()))))).symlink_to(hw, target_is_directory=True)

    def test_separate_instances_sensors_and_no_control_access(self):
        self.usb('1-1', '0b05:1988', 'ROG RYUJIN II', 'rog_ryujin',
                 {'temp1_input': '27875', 'temp1_label': 'Coolant temp', 'fan1_input': '0', 'pwm1': 'never read'})
        self.usb('1-2', '0b05:1988', 'ROG RYUJIN II', 'rog_ryujin', {'fan1_input': '1490'})
        original_open = Path.open
        def guarded_open(path, mode='r', **kwargs):
            self.assertEqual(mode, 'r')
            self.assertNotEqual(path.name, 'pwm1')
            return original_open(path, mode, **kwargs)
        with patch.object(Path, 'open', guarded_open):
            first, second = host.read_host(self.root, self.db)['coolers']
        self.assertEqual((first['port'], second['port']), ('1-1', '1-2'))
        self.assertEqual([(s['value'], s['unit']) for s in first['sensors']], [(0, 'rpm'), (27.875, '°C')])
        self.assertEqual(second['sensors'][0]['value'], 1490)
        self.assertEqual(first['pwm_channels'], 1)

    def test_other_brands_unknown_devices_and_no_cross_device_sensors(self):
        self.usb('2-1', '1e71:3008', 'Kraken Z')
        self.usb('2-2', '1b1c:0c20', 'H100i')
        self.usb('2-3', 'ffff:2222', 'USB Temperature Sensor', 'other', {'temp1_input': '88000'})
        self.usb('2-4', 'ffff:2223', 'Prototype liquid cooler')
        coolers = host.read_host(self.root, self.db)['coolers']
        self.assertEqual([c['port'] for c in coolers], ['2-1', '2-2', '2-4'])
        self.assertIn('screen_driver', coolers[0]['features'])
        self.assertNotIn('display', coolers[1]['features'])
        self.assertEqual(coolers[2]['evidence'], 'usb_description')
        self.assertFalse(any(c['sensors'] for c in coolers))
        (self.root / 'bus/usb/devices/2-2').unlink()
        self.assertEqual(len(host.read_host(self.root, self.db)['coolers']), 2)

    def test_unknown_usb_with_known_hwmon_and_unreadable_input(self):
        self.usb('3-1', 'abcd:1234', 'USB device', 'nzxt_kraken3', {'temp1_input': 'error'})
        item, = host.read_host(self.root, self.db)['coolers']
        self.assertEqual((item['evidence'], item['features'], item['sensors'][0]['value']), ('kernel', [], None))

    def test_family_variants_and_shared_usb_id(self):
        self.usb('1-1', '1e71:1715', 'Kraken M22')
        self.usb('1-2', '2433:b200', '690LC')
        self.usb('1-3', '1e71:300c', 'Kraken')
        m22, shared, partial = host.read_host(self.root, self.db)['coolers']
        self.assertEqual(m22['features'], ['lighting'])
        self.assertEqual((shared['name'], shared['features']), ('Asetek 690LC', []))
        self.assertNotIn('screen_driver', partial['features'])

    def test_dmi_independent_of_usb_and_absent_slots(self):
        files(self.root / 'class/dmi/id', {'board_vendor': 'ASRock', 'board_name': 'B650'})
        self.db.write_text('E:MEMORY_DEVICE_0_PRESENT=0\nE:MEMORY_DEVICE_0_PART_NUMBER=Unknown\n'
                           'E:MEMORY_DEVICE_1_SIZE=34359738368\nE:MEMORY_DEVICE_1_MANUFACTURER=Corsair\n'
                           'E:MEMORY_DEVICE_1_PART_NUMBER=CMH64\nE:MEMORY_DEVICE_1_CONFIGURED_SPEED_MTS=6000\n')
        machine = host.read_host(self.root, self.db)
        self.assertEqual((machine['board']['name'], len(machine['memory']), machine['coolers']), ('B650', 1, []))
        self.assertEqual((machine['memory'][0]['part'], machine['memory'][0]['mt_s']), ('CMH64', 6000))

    def test_dedicated_policy_full_registry_and_selective_rules(self):
        available = json.loads(rgb.BASE.read_text())['Detectors']['detectors']
        self.assertFalse(any(available.values()))
        for usb, names in host.CATALOG['board_usb'].items():
            self.assertFalse(set(names) - available.keys(), usb)
        selected = rgb.detected_names(['1462:7d70', '1e71:3008'], [{'vendor': 'Corsair'}], 'MSI', True)
        self.assertIn('MSI Mystic Light MS_7D70', selected)
        self.assertIn('Corsair DRAM', selected)
        self.assertIn('ENE SMBus DRAM', rgb.detected_names([], [{'vendor': 'G.Skill'}], 'Gigabyte', True))
        self.assertEqual(rgb.detected_names(['048d:5702'], [], '', False), {'Gigabyte RGB Fusion 2 USB'})
        self.assertEqual(rgb.detected_names(['0b05:1988'], [], 'Unknown', False), set())
        self.assertFalse(set(host.CATALOG['board_usb']) & set(host.CATALOG['cooler_usb']))
        rules = '\n'.join(rgb.access_rules('tester'))
        self.assertNotIn('"1988"', rules)
        self.assertNotIn('"0666"', rules)
        with self.assertRaises(ValueError):
            list(rgb.access_rules('bad"group'))

    def test_detect_memory_bus_requires_driver_and_matching_adapter(self):
        pci = self.root / 'devices/pci'
        driver = self.root / 'drivers/piix4_smbus'
        driver.mkdir(parents=True)
        parent = self.root / 'class/i2c-dev'
        parent.mkdir(parents=True)
        for i, label in enumerate(('SMBus PIIX4 adapter port 0 at 0b00', 'SMBus PIIX4 adapter port 2 at 0b00', 'Display DDC')):
            node = files(pci / f'i2c-{i}' / 'i2c-dev' / f'i2c-{i}', {'name': label})
            (parent / node.name).symlink_to(node, target_is_directory=True)
        self.assertEqual(rgb.memory_buses(self.root), [])
        (pci / 'driver').symlink_to(driver, target_is_directory=True)
        self.assertEqual([p.name for p in rgb.memory_buses(self.root)], ['i2c-0'])
