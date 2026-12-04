import unittest
from unittest.mock import patch
from hardware import AURA_ID, LCD_ID
from device_profiles import (AURA_CONFIG, build_plan, decode_firmware,
                             validate_trial_packet, verify_profile)
import control_trial


def firmware(device):
    return (b'\xec\x02\0AURJ1-S750-0104' if device == LCD_ID else b'\xec\x02AULA3-6K75-0214').ljust(65, b'\0')


class ProfileTests(unittest.TestCase):
    def test_real_firmware_offsets(self):
        self.assertEqual(decode_firmware(LCD_ID, firmware(LCD_ID)), 'AURJ1-S750-0104')
        self.assertEqual(decode_firmware(AURA_ID, firmware(AURA_ID)), 'AULA3-6K75-0214')

    def test_profile_exact_match(self):
        verify_profile(LCD_ID, firmware(LCD_ID))
        config = b'\xec\x30\0\0' + AURA_CONFIG
        verify_profile(AURA_ID, firmware(AURA_ID), config)
        for changed in (config[:-1], config[:6] + b'\xff' + config[7:]):
            with self.assertRaises(ValueError):
                verify_profile(AURA_ID, firmware(AURA_ID), changed)
        with self.assertRaises(ValueError):
            verify_profile(LCD_ID, firmware(LCD_ID).replace(b'0104', b'0105'))

    def test_built_plans_are_valid_and_device_specific(self):
        for action in ('lcd-animation-1', 'aura-off', 'aura-color'):
            device, packets = build_plan(action)
            for packet in packets:
                self.assertEqual(len(validate_trial_packet(device, packet)), 65)
                with self.assertRaises(ValueError):
                    validate_trial_packet(AURA_ID if device == LCD_ID else LCD_ID, packet)

    def test_no_other_opcodes_allowed(self):
        for device in (LCD_ID, AURA_ID):
            for opcode in range(256):
                if opcode in (0x35, 0x40, 0x51, 0x5d):
                    continue
                with self.assertRaises(ValueError):
                    validate_trial_packet(device, bytes((0xec, opcode, 0, 0)))

    def test_aura_rejects_extra_led_and_shutdown_state(self):
        for packet in ('ec40840002ffffff', 'ec35000001ff', 'ec3505000000'):
            with self.assertRaises(ValueError):
                validate_trial_packet(AURA_ID, bytes.fromhex(packet))

    def test_color_is_one_fixed_zone(self):
        _, packets = build_plan('aura-color', '123456')
        self.assertEqual(packets[-1], bytes.fromhex('ec40840001123456'))
        with self.assertRaises(ValueError):
            build_plan('aura-color', 'FFFFFFFF')

    def test_denied_trial_never_writes(self):
        with patch.object(control_trial.os, 'write') as write:
            with self.assertRaises(ValueError):
                control_trial.send_trial(123, LCD_ID, bytes.fromhex('ec210000ff'))
            write.assert_not_called()

    def test_cooling_gate(self):
        for reading in ({}, {'cpu': 40, 'liquid': 28, 'pump': 0},
                        {'cpu': 90, 'liquid': 28, 'pump': 2700}):
            with self.assertRaises(ValueError):
                control_trial.check_cooling(reading)
        control_trial.check_cooling({'cpu': 42, 'liquid': 28.5, 'pump': 2730})

    def test_short_write_stops(self):
        with patch.object(control_trial.os, 'write', return_value=12):
            with self.assertRaises(OSError):
                control_trial.send_trial(123, AURA_ID, bytes.fromhex('ec3500000000'))


if __name__ == '__main__':
    unittest.main()
