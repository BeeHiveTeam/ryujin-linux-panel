"""List motherboard and DRAM zones through the loopback OpenRGB SDK."""
import socket
import struct
import time


ADDRESS = ("127.0.0.1", 6742)
HEADER = struct.Struct("<4sIII")
UINT = struct.Struct("<I")
VERSION = 1  # Index-based inventory, supported by OpenRGB 1.1.
DEVICE_TYPES = {0: "motherboard", 1: "memory"}
MAX_PACKET = 1024 * 1024


class ProtocolError(ValueError):
    pass


def remaining(deadline):
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError("OpenRGB inventory timed out")
    return timeout


def receive(sock, size, deadline):
    result = bytearray()
    while len(result) < size:
        sock.settimeout(remaining(deadline))
        chunk = sock.recv(min(size - len(result), 65536))
        if not chunk:
            raise ProtocolError("Incomplete SDK response")
        result.extend(chunk)
    return result


def request(sock, deadline, device, command, payload=b""):
    sock.settimeout(remaining(deadline))
    sock.sendall(HEADER.pack(b"ORGB", device, command, len(payload)) + payload)
    magic, index, reply, size = HEADER.unpack(receive(sock, HEADER.size, deadline))
    if magic != b"ORGB" or size > MAX_PACKET:
        raise ProtocolError("Invalid SDK packet")
    if reply == 100:  # Indices are stale when the device list changes mid-read.
        raise ProtocolError("Device list changed")
    if reply != command or index != device:
        raise ProtocolError("Unexpected SDK response")
    return receive(sock, size, deadline)


class Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.pos = 0

    def take(self, size):
        start = self.pos
        self.pos += size
        if self.pos > len(self.data):
            raise ProtocolError("Truncated controller description")
        return self.data[start:self.pos]

    def u16(self):
        return int.from_bytes(self.take(2), "little")

    def u32(self):
        return int.from_bytes(self.take(4), "little")

    def string(self):
        raw = self.take(self.u16())
        if not raw or raw[-1] != 0:
            raise ProtocolError("Invalid SDK string")
        return bytes(raw[:-1]).decode("utf-8", errors="replace")


def read_controller(payload):
    data = Reader(payload)
    if data.u32() != len(payload):
        raise ProtocolError("Invalid controller length")
    device_type = DEVICE_TYPES.get(data.u32())
    if device_type is None:
        return None
    name = data.string()
    # Vendor, description, version, serial and location precede the mode table in v1.
    for _ in range(5):
        data.string()
    modes = data.u16()
    data.take(4)  # active mode
    for _ in range(modes):
        data.string()
        data.take(9 * 4)  # v1 mode properties, then a variable-length color array
        data.take(4 * data.u16())
    zones = []
    for _ in range(data.u16()):
        zone_name = data.string()
        data.take(4)  # zone type
        minimum, maximum, count = data.u32(), data.u32(), data.u32()
        data.take(data.u16())  # optional matrix map
        zones.append({"name": zone_name, "leds": count, "minimum": minimum, "maximum": maximum})
    for _ in range(data.u16()):  # LED descriptors
        data.string()
        data.take(4)
    data.take(4 * data.u16())  # LED colors
    if data.pos != len(payload):
        raise ProtocolError("Unexpected controller fields")
    return {"name": name, "type": device_type, "zones": zones}


def read_inventory():
    deadline = time.monotonic() + 3
    with socket.create_connection(ADDRESS, timeout=remaining(deadline)) as sock:
        version = request(sock, deadline, 0, 40, UINT.pack(VERSION))
        if len(version) != 4 or UINT.unpack(version)[0] < VERSION:
            raise ProtocolError("Incompatible SDK protocol")
        count = request(sock, deadline, 0, 0)
        if len(count) != 4 or UINT.unpack(count)[0] > 64:
            raise ProtocolError("Unexpected controller count")
        devices = []
        for index in range(UINT.unpack(count)[0]):
            controller = read_controller(request(sock, deadline, index, 1, UINT.pack(VERSION)))
            if controller is not None:
                devices.append(controller)
    return devices
