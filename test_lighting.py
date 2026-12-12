import io
import struct
import unittest
from unittest.mock import patch

import openrgb_inventory as sdk
from validation import parse_request


def string(value):
    encoded = value.encode() + b'\0'
    return struct.pack('<H', len(encoded)) + encoded


def model(kind=1, mode=0, colors=(0x00332211, 0x00665544), names=('Fury Slot 1', 'Fury Slot 2'),
          counts=(1, 1), location='i2c-1', segment=False):
    payload = struct.pack('<I', kind)
    for field in ('Controller', 'Vendor', 'Lighting device', 'FW', '', location):
        payload += string(field)
    payload += struct.pack('<HI', 2, mode)
    for name, per_led in (('Direct', 1), ('Rainbow', 0)):
        payload += string(name) + struct.pack('<11IH', *([0] * 10), per_led, 0)
    payload += struct.pack('<H', len(names))
    for idx, (name, count) in enumerate(zip(names, counts)):
        payload += string(name) + struct.pack('<4IHH', 1, 0, max(1, count), count, 0, int(segment))
        if segment:
            payload += string('Part') + struct.pack('<IIIHI', 1, 0, count, 0, 0)
        payload += struct.pack('<IIH', 0, 0, 0) + string('Zone ' + str(idx + 1))
    payload += struct.pack('<H', sum(counts)) + b''.join(string('LED') for _ in range(sum(counts)))
    payload += struct.pack('<H', len(colors)) + b''.join(sdk.UINT.pack(c) for c in colors)
    payload += struct.pack('<H', 1) + string('User LED name') + sdk.UINT.pack(0) + string('') + sdk.UINT.pack(3) + b'{}\0'
    return sdk.UINT.pack(len(payload) + 4) + payload


class Wire:
    def __init__(self, packets):
        self.stream = io.BytesIO(b''.join(sdk.HEADER.pack(b'ORGB', dev, cmd, len(raw)) + raw
                                          for dev, cmd, raw in packets))
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stream.close()

    def settimeout(self, seconds):
        pass

    def recv(self, size):
        return self.stream.read(min(size, 13))

    def sendall(self, packet):
        _, dev, cmd, length = sdk.HEADER.unpack_from(packet)
        assert length == len(packet) - sdk.HEADER.size
        self.sent.append((dev, cmd, packet[sdk.HEADER.size:]))


def ack(device, command, status=0):
    return device, 10, sdk.ACK.pack(command, status)


def inventory_packets(payload, device=712, extra=()):
    return [(0, 40, sdk.UINT.pack(6)), (0, 51, b'OpenRGB\0'), ack(0, 40),
            (0, 0, struct.pack('<II', 1, device)), ack(0, 0),
            (device, 1, payload), ack(device, 1), *extra]


class LightingTests(unittest.TestCase):
    def test_impossible_zone_capacity_blocks_all_targets(self):
        payload = model(counts=(2, 0))
        prefix = string('Fury Slot 1')
        bad = payload.replace(prefix + struct.pack('<4I', 1, 0, 2, 2),
                              prefix + struct.pack('<4I', 1, 0, 1, 2))
        self.assertNotEqual(bad, payload)
        self.assertFalse(any('target' in z for z in sdk.read_controller(bad, 6, 712)['zones']))

    def test_sends_zone_only_and_reads_back_on_same_stable_id(self):
        before = model(segment=True)
        target = sdk.read_controller(before, 6, 712)['zones'][1]['target']
        after = model(colors=(0x00332211, 0x00CCBBAA), segment=True)
        wire = Wire(inventory_packets(before, extra=[ack(712, 1051), (712, 1, after), ack(712, 1)]))
        with patch.object(sdk.socket, 'create_connection', return_value=wire):
            self.assertEqual(sdk.change_zone(target, '#aabbcc')['color'], '#AABBCC')
        self.assertEqual([cmd for _,cmd,_ in wire.sent], [40, 0, 1, 1051, 1])
        self.assertEqual(wire.sent[3], (712, 1051, struct.pack('<IIH', 14, 1, 1) + bytes.fromhex('aabbcc00')))
        self.assertEqual(sdk.read_controller(after, 6, 712)['zones'][0]['color'], '#112233')

    def test_off_is_black_on_every_led_in_selected_zone(self):
        before = model(counts=(2, 1), colors=(10, 20, 30))
        after = model(counts=(2, 1), colors=(0, 0, 30))
        target = sdk.read_controller(before, 6, 712)['zones'][0]['target']
        wire = Wire(inventory_packets(before, extra=[ack(712,1051),(712,1,after),ack(712,1)]))
        with patch.object(sdk.socket,'create_connection',return_value=wire):
            self.assertEqual(sdk.change_zone(target,'#000000')['color'], '#000000')
        self.assertEqual(wire.sent[3][2], struct.pack('<IIH',18,0,2) + bytes(8))

    def test_async_color_notifications_interleave_with_ack_and_readback(self):
        target = sdk.read_controller(model(), 6, 712)['zones'][0]['target']
        signal = struct.pack('<IIHI', 14, 0, 1, 0xAA5511)
        new_state = model(colors=(0xAA5511, 0x665544))
        wire = Wire(inventory_packets(model(), extra=[
            (712, 1150, signal), ack(712, 1051), (996, 1150, signal),
            (712, 1, new_state), (712, 1150, signal), ack(712, 1)]))
        with patch.object(sdk.socket, 'create_connection', return_value=wire):
            self.assertEqual(sdk.change_zone(target, '#1155AA')['color'], '#1155AA')
        self.assertEqual([cmd for _,cmd,_ in wire.sent], [40, 0, 1, 1051, 1])

    def test_layout_notification_aborts_without_retry(self):
        wire = Wire(inventory_packets(model(), extra=[(712, 1150, struct.pack('<II', 8, 3))]))
        target = sdk.read_controller(model(), 6, 712)['zones'][0]['target']
        with patch.object(sdk.socket, 'create_connection', return_value=wire), self.assertRaises(sdk.ZoneConflict):
            sdk.change_zone(target, '#112233')
        self.assertEqual(sum(cmd == 1051 for _,cmd,_ in wire.sent), 1)

    def test_changed_device_or_zone_never_receives_stale_command(self):
        target = sdk.read_controller(model(),6,712)['zones'][0]['target']
        for dev,payload in [(713,model()),(712,model(location='other bus')),(712,model(names=('Fury Slot 2','Fury Slot 1')))]:
            wire = Wire(inventory_packets(payload,dev))
            with self.subTest(dev=dev), patch.object(sdk.socket,'create_connection',return_value=wire):
                with self.assertRaises(sdk.ZoneConflict):
                    sdk.change_zone(target,'#010203')
                self.assertEqual([cmd for _,cmd,_ in wire.sent],[40,0,1])

    def test_non_target_devices_headers_no_colors_and_unknown_layout(self):
        self.assertIsNone(sdk.read_controller(model(kind=4),6,712))
        board = sdk.read_controller(model(kind=0,names=('Aura Mainboard','ARGB Header')),6,712)
        self.assertIn('target',board['zones'][0])
        self.assertNotIn('target',board['zones'][1])
        empty = sdk.read_controller(model(counts=(0,1),colors=(0,)),6,712)
        self.assertNotIn('target',empty['zones'][0])
        mismatch = sdk.read_controller(model(colors=(4,)),6,712)
        self.assertFalse(any('target' in z for z in mismatch['zones']))

    def test_effect_does_not_change_implicitly(self):
        before = model(mode=1)
        target = sdk.read_controller(before,6,712)['zones'][0]['target']
        wire = Wire(inventory_packets(before))
        with patch.object(sdk.socket,'create_connection',return_value=wire), self.assertRaises(sdk.ZoneConflict):
            sdk.change_zone(target,'#112233')
        self.assertEqual([cmd for _,cmd,_ in wire.sent], [40,0,1])
        description = model()[4:]
        mode_event = struct.pack('<II', 8 + len(description), 1) + description
        wire = Wire(inventory_packets(before, extra=[(712,1150,mode_event), ack(712,1100),(712,1,model()),ack(712,1)]))
        with patch.object(sdk.socket,'create_connection',return_value=wire):
            self.assertEqual(sdk.change_zone(target)['mode'],'Direct')
        self.assertEqual(wire.sent[3], (712,1100,b''))

    def test_rejected_unverified_or_interrupted_write_is_never_retried(self):
        target = sdk.read_controller(model(),6,712)['zones'][0]['target']
        for extra in ([ack(712,1051,4)], [ack(712,1051),(712,1,model()),ack(712,1)], [(0,100,b'')]):
            wire = Wire(inventory_packets(model(),extra=extra))
            with patch.object(sdk.socket,'create_connection',return_value=wire), self.assertRaises(sdk.ProtocolError):
                sdk.change_zone(target,'#FFEEFF')
            self.assertEqual(sum(cmd==1051 for _,cmd,_ in wire.sent),1)

    def test_strict_http_action_schemas(self):
        target='a'*64
        self.assertEqual(parse_request('/api/openrgb/direct', {'target':target}),(target,None))
        self.assertEqual(parse_request('/api/openrgb/zone', {'target':target,'color':'#004499'}),(target,'#004499'))
        for data in ({'device':0,'zone':0,'color':'#004499'}, {'target':target,'color':None},
                     {'target':target,'color':'012345'}, {'target':target,'color':'#ff00ff','all':True}):
            with self.assertRaises(ValueError):
                parse_request('/api/openrgb/zone',data)
