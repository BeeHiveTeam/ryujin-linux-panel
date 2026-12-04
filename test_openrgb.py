import io
import struct
import unittest
from unittest.mock import patch

import openrgb_inventory as sdk


def string(value):
    raw = value.encode() + b"\0"
    return struct.pack("<H", len(raw)) + raw


def device_payload():
    # SDK v1 capture shape: one mode with a color, two zones, one LED.
    result = struct.pack("<I", 0)
    for text in ("Board", "ASUS", "", "1", "", ""):
        result += string(text)
    result += struct.pack("<HI", 1, 0)
    result += string("Direct") + struct.pack("<9IHI", *([0] * 9), 1, 0x112233)
    result += struct.pack("<H", 2)
    result += string("Onboard") + struct.pack("<4IH", 0, 1, 1, 1, 0)
    result += string("Header 1") + struct.pack("<4IH", 1, 0, 500, 0, 0)
    result += struct.pack("<H", 1) + string("LED 1") + struct.pack("<IHI", 0, 1, 0)
    return struct.pack("<I", len(result) + 4) + result


class Wire:
    def __init__(self, packets):
        self.data = io.BytesIO(b"".join(struct.pack("<4sIII", b"ORGB", 0, cmd, len(p)) + p
                                       for cmd, p in packets))
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.data.close()

    def recv(self, size):
        return self.data.read(min(3, size))

    def settimeout(self, seconds):
        pass

    def sendall(self, data):
        self.sent.append(data)


class InventoryTests(unittest.TestCase):
    def test_fragmented_responses_and_only_inventory_requests(self):
        wire = Wire([(40, struct.pack("<I", 1)), (0, struct.pack("<I", 1)), (1, device_payload())])
        with patch.object(sdk.socket, "create_connection", return_value=wire):
            board, = sdk.read_inventory()
        self.assertEqual((board["type"], board["name"]), ("motherboard", "Board"))
        self.assertEqual([(z["name"], z["leds"], z["maximum"]) for z in board["zones"]],
                         [("Onboard", 1, 1), ("Header 1", 0, 500)])
        self.assertEqual([(struct.unpack_from("<I", packet, 8)[0], packet[16:]) for packet in wire.sent],
                         [(40, b"\x06\0\0\0"), (0, b""), (1, b"\x01\0\0\0")])
        self.assertNotIn("target", board["zones"][0])  # legacy index-based inventory is read only

    def test_rediscovery_does_not_mix_indices(self):
        wire = Wire([(40, struct.pack("<I", 1)), (0, struct.pack("<I", 1)), (100, b"")])
        with patch.object(sdk.socket, "create_connection", return_value=wire), self.assertRaises(sdk.ProtocolError):
            sdk.read_inventory()

    def test_online_empty_inventory(self):
        wire = Wire([(40, struct.pack("<I", 1)), (0, struct.pack("<I", 0))])
        with patch.object(sdk.socket, "create_connection", return_value=wire):
            self.assertEqual(sdk.read_inventory(), [])

    def test_truncated_device_does_not_publish_partial_zones(self):
        truncated = device_payload()[:-5]
        with self.assertRaises(sdk.ProtocolError):
            sdk.read_controller(struct.pack("<I", len(truncated)) + truncated[4:])
