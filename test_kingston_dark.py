import unittest
from unittest.mock import patch

import kingston_dark as dark


def ram(direct=True):
    return {'type': 'memory', 'name': dark.MODEL, 'direct': direct, 'zones': [
        {'name': name, 'leds': 12, 'target': str(i) * 64, 'color': '#000000'}
        for i, name in enumerate(dark.SLOTS, 1)]}


class StartupLighting(unittest.TestCase):
    def test_explicit_writes_even_when_sdk_initially_black(self):
        board = dict(ram(), type='motherboard')
        m = ram()
        with patch.object(dark.rgb, 'read_inventory', return_value=[board, m]), patch.object(dark.rgb, 'change_zone') as set_zone:
            dark.apply()
        self.assertEqual([c.args for c in set_zone.call_args_list], [('1'*64, dark.BLACK), ('2'*64, dark.BLACK)])

    def test_selects_direct_only_on_the_memory_controller(self):
        with patch.object(dark.rgb, 'read_inventory', side_effect=[[ram(False)], [ram()]]), patch.object(dark.rgb, 'change_zone') as set_zone:
            dark.apply()
        self.assertEqual([c.args for c in set_zone.call_args_list], [('1'*64, None), ('1'*64, dark.BLACK), ('2'*64, dark.BLACK)])

    def test_wrong_device_or_missing_slot_cannot_be_written(self):
        for invalid in [dict(ram(), type='motherboard'), dict(ram(), name='Other'), dict(ram(), zones=ram()['zones'][:1])]:
            with self.subTest(invalid=invalid), patch.object(dark.rgb, 'read_inventory', return_value=[invalid]), patch.object(dark.rgb, 'change_zone') as write:
                with self.assertRaises(TimeoutError):
                    dark.wait_for_memory(0)
                write.assert_not_called()
        with patch.object(dark.rgb, 'read_inventory', return_value=[ram(),ram()]), self.assertRaises(ValueError):
            dark.get_memory()

    def test_write_failure_is_not_replayed(self):
        with patch.object(dark.rgb, 'read_inventory', return_value=[ram()]), patch.object(dark.rgb, 'change_zone', side_effect=OSError()) as write:
            with self.assertRaises(OSError):
                dark.apply()
            self.assertEqual(write.call_count, 1)

    def test_fresh_inventory_required_after_both_updates(self):
        changed = ram()
        changed['zones'][0]['color'] = '#AABBCC'
        with patch.object(dark.rgb, 'read_inventory', side_effect=[[ram()], [changed]]), patch.object(dark.rgb, 'change_zone'), self.assertRaises(ValueError):
            dark.apply()
