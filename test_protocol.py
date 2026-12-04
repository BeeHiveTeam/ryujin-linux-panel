import unittest
from unittest.mock import patch
from hardware import AURA_ID, LCD_ID
from protocol import validate_packet
import probe_devices


class ProtocolTests(unittest.TestCase):
    def test_query_mode_denies_every_other_opcode(self):
        for device in (AURA_ID, LCD_ID):
            for opcode in range(256):
                if opcode == 0x82 or (device == AURA_ID and opcode == 0xb0):
                    self.assertEqual(len(validate_packet(device, bytes((0xec, opcode)), queries_only=True)), 65)
                else:
                    with self.assertRaises(ValueError):
                        validate_packet(device, bytes((0xec, opcode)), queries_only=True)

    def test_cooling_reset_flash_bulk_and_unknown_settings_denied(self):
        for device in (AURA_ID, LCD_ID):
            for opcode in (0x1a, 0x21, 0x3f, 0x5c, 0x71, 0x72, 0x73, 0x7f, 0xd0):
                with self.assertRaises(ValueError):
                    validate_packet(device, bytes((0xec, opcode, 0, 0)))

    def test_aura_channel_requires_configuration(self):
        command = bytes.fromhex('ec3502000000')
        with self.assertRaises(ValueError):
            validate_packet(AURA_ID, command)
        self.assertEqual(len(validate_packet(AURA_ID, command, aura_channels=(2,))), 65)

    def test_probe_blocks_command_before_write(self):
        with patch.object(probe_devices.os, 'write') as write:
            with self.assertRaises(ValueError):
                probe_devices.query(123, LCD_ID, 0x21)
            write.assert_not_called()

    def test_layout_cannot_cross_device(self):
        with self.assertRaises(ValueError):
            validate_packet(AURA_ID, bytes.fromhex('ec5121'))


if __name__ == '__main__':
    unittest.main()
