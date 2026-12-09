"""Replay captured LCD profiles with all HID and sensor access replaced."""
from contextlib import ExitStack, nullcontext
from io import BytesIO
import json
import unittest
from unittest.mock import patch

import lcd_power as lcd


def report(prefix):
    return bytes.fromhex(prefix).ljust(65, b'\0')


DEFAULT = report('ec5c000064000064140000001e140000')
DARK = report('ec5c000064000064000000001e140000')
OFF = report('ec5c000064000164000000001e140000')
SET = report('ec5c010064000164000000001e140000')
FW = (bytes.fromhex('ec0200') + b'AURJ1-S750-0104').ljust(65, b'\0')
READS = [report('ec82'), report('ecdc'), report('ecdc')]


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.handle = self.mock('lcd_handle', side_effect=lambda: nullcontext(7))
        self.write = self.mock('os.write', return_value=65)
        self.reply = self.mock('os.read')
        self.ready = self.mock('select.select', return_value=([7], [], []))
        self.mock('time.sleep')
        self.sensors = self.mock('sensors', return_value={'pump': 2730, 'liquid': 28, 'cpu': 43})

    def mock(self, name, **options):
        return self.stack.enter_context(patch('lcd_power.' + name, **options))

    def packets(self):
        return [call.args[1] for call in self.write.call_args_list]

    def test_read_and_repeated_off_on_dark_profiles_only_query(self):
        for profile, expected in ((DARK, 'observed_off'), (OFF, 'off')):
            for action in ('read', 'off'):
                with self.subTest(profile=expected, action=action):
                    self.write.reset_mock()
                    self.reply.side_effect = [FW, profile, profile]
                    code, state = lcd.operate(action)
                    self.assertEqual((code, state['profile'], state['set_attempts']), (200, expected, 0))
                    self.assertEqual(self.packets(), READS)
                    self.assertIsNone(state['physical_power'])
        self.sensors.assert_not_called()

    def test_default_to_dark_exactly_once_and_verified_by_two_new_gets(self):
        for after in (DARK, OFF):
            with self.subTest(after=after.hex()):
                self.write.reset_mock()
                self.sensors.reset_mock()
                self.reply.side_effect = [FW, DEFAULT, DEFAULT, SET, FW, after, after]
                code, state = lcd.operate('off')
                self.assertEqual((code, state['set_attempts'], state['ack']), (200, 1, True))
                self.assertEqual(self.packets(), READS + [SET] + READS)
                self.assertEqual(self.sensors.call_count, 2)

    def test_missing_ack_followed_by_verified_get_has_no_retry(self):
        self.reply.side_effect = [FW, DEFAULT, DEFAULT, FW, DARK, DARK]
        self.ready.side_effect = [([7], [], [])] * 3 + [([], [], [])] + [([7], [], [])] * 3
        code, state = lcd.operate('off')
        self.assertEqual((code, state['ack'], state['profile']), (200, False, 'observed_off'))
        self.assertEqual(self.packets(), READS + [SET] + READS)

    def test_unchanged_unconfirmed_or_disconnected_after_set_stops(self):
        for replies, expected, profile in (([FW, DEFAULT, DEFAULT], 409, 'default'),
                                           ([OSError('disconnected')], 503, 'unknown')):
            with self.subTest(expected=expected):
                self.write.reset_mock()
                self.reply.side_effect = [FW, DEFAULT, DEFAULT, SET] + replies
                code, state = lcd.operate('off')
                self.assertEqual((code, state['can_off'], state['set_attempts'], state['profile']),
                                 (expected, False, 1, profile))
                self.assertEqual(self.packets().count(SET), 1)

    def test_short_write_is_not_retried(self):
        self.write.side_effect = [65, 65, 65, 10, 65, 65, 65]
        self.reply.side_effect = [FW, DEFAULT, DEFAULT, FW, DEFAULT, DEFAULT]
        code, state = lcd.operate('off')
        self.assertEqual((code, state['ack'], state['set_attempts']), (409, False, 1))
        self.assertEqual(self.packets(), READS + [SET] + READS)

    def test_unknown_firmware_profile_unstable_or_short_state_never_written(self):
        modified = DEFAULT[:-1] + b'\x01'
        for replies, expected in (([b'\xec\x02\x00wrong'], 503),
                                  ([FW, modified, modified], 409),
                                  ([FW, DARK, DEFAULT], 503),
                                  ([FW, DEFAULT[:-1], DEFAULT[:-1]], 503)):
            with self.subTest(expected=expected, replies=replies):
                self.write.reset_mock()
                self.reply.side_effect = replies
                code, state = lcd.operate('off')
                self.assertEqual((code, state['can_off'], state['set_attempts']), (expected, False, 0))
                self.assertNotIn(SET, self.packets())

    def test_missing_cooling_sample_and_busy_interface_never_write(self):
        self.reply.side_effect = [FW, DEFAULT, DEFAULT]
        self.sensors.return_value = {}
        self.assertEqual(lcd.operate('off')[0], 409)
        self.assertEqual(self.packets(), READS)
        self.write.reset_mock()
        self.handle.side_effect = BlockingIOError()
        self.assertEqual(lcd.operate('off')[0], 503)
        self.write.assert_not_called()

    def test_socket_protocol_has_no_arbitrary_actions(self):
        for word in (b'on\n', b'restore\n', SET, b'off\nmore'):
            reply = BytesIO()
            lcd.serve(BytesIO(word), reply)
            self.assertEqual(json.loads(reply.getvalue())['status'], 400)
        self.handle.assert_not_called()
