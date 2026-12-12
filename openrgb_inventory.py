"""Loopback OpenRGB inventory and zone-scoped lighting, using stable v6 device IDs."""
import hashlib
import json
import re
import socket
import struct
import threading
import time
from contextlib import contextmanager


ADDRESS = ("127.0.0.1", 6742)
HEADER = struct.Struct("<4sIII")
UINT = struct.Struct("<I")
ACK = struct.Struct("<II")
DEVICE_TYPES = {0: "motherboard", 1: "memory"}
MAX_PACKET = 1024 * 1024
UPDATE_ZONE = 1051
SET_DIRECT = 1100
SIGNAL_UPDATE = 1150
WRITE_LOCK = threading.Lock()


class ProtocolError(ValueError):
    pass


class ZoneConflict(ProtocolError):
    pass


def remaining(deadline):
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError("OpenRGB timed out")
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

    def mode(self, version):
        name = self.string()
        # v1 includes mode value; v6 omits it and adds 3 brightness fields.
        self.take(4 * (10 if version == 6 else 8))
        color_mode = self.u32()
        self.take(4 * self.u16())
        return name, color_mode

    def zone(self, version):
        name = self.string()
        self.take(4)  # geometry type
        minimum, maximum, count = self.u32(), self.u32(), self.u32()
        self.take(self.u16())  # optional matrix map
        if version == 6:
            for _ in range(self.u16()):
                self.string()
                self.take(12)  # segment type, start and length
                self.take(self.u16())
                self.take(4)  # segment flags
            self.take(8)  # zone flags and active zone mode
            for _ in range(self.u16()):
                self.mode(version)
            self.string()  # zone display name
        return {"name": name, "minimum": minimum, "maximum": maximum, "leds": count}


def read_controller(payload, version=1, device_id=0):
    data = Reader(payload)
    if data.u32() != len(payload):
        raise ProtocolError("Invalid controller length")
    kind = DEVICE_TYPES.get(data.u32())
    if kind is None:
        return None
    identity = [data.string() for _ in range(6)]  # name, vendor, description, FW, serial, location
    mode_count, active = data.u16(), data.u32()
    modes = [data.mode(version) for _ in range(mode_count)]
    zones = [data.zone(version) for _ in range(data.u16())]
    led_count = data.u16()
    for _ in range(led_count):
        data.string()
        if version == 1:
            data.take(4)  # internal LED value
    color_count = data.u16()
    colors = data.take(4 * color_count)
    if version == 6:
        for _ in range(data.u16()):
            data.string()  # customized LED display name
        data.take(4)
        data.string()
        data.take(data.u32())  # device-specific configuration
    if data.pos != len(payload):
        raise ProtocolError("Unexpected controller fields")

    direct = ("Direct", 1)  # MODE_COLORS_PER_LED
    active_mode = modes[active] if active < len(modes) else ("", 0)
    layout = [(z["name"], z["leds"]) for z in zones]
    complete = (sum(count for _, count in layout) == color_count == led_count
                and all(z["minimum"] <= z["leds"] <= z["maximum"] for z in zones))
    direct_supported = modes.count(direct) == 1 and sum(m[0] == "Direct" for m in modes) == 1
    prefix = json.dumps([device_id, kind, identity, layout], ensure_ascii=True).encode()
    offset = 0
    for index, zone in enumerate(zones):
        count = zone["leds"]
        zone["color"] = None
        if complete and count and active_mode == direct:
            values = colors[offset * 4:(offset + count) * 4]
            first = bytes(values[:3])
            if all(bytes(values[i:i+3]) == first for i in range(0, len(values), 4)):
                zone["color"] = "#" + first.hex().upper()
        offset += count
        on_board = re.search(r'\b(?:mainboard|motherboard|onboard|on-board)\b', zone["name"], re.I)
        if (version == 6 and direct_supported and complete and 0 < count <= 4096
                and (kind == "memory" or on_board and not re.search(r'header|strip', zone["name"], re.I))):
            # A stale UI cannot redirect a write to a different device, DIMM or layout.
            zone["target"] = hashlib.sha256(prefix + UINT.pack(index)).hexdigest()
    return {"name": identity[0], "type": kind, "mode": active_mode[0],
            "direct": active_mode == direct, "zones": zones}


class Session:
    def __init__(self, sock, deadline):
        self.sock, self.deadline = sock, deadline
        self.direct_device = None
        self.send(0, 40, UINT.pack(6))
        version = self.packet(0, 40)
        if len(version) != 4 or UINT.unpack(version)[0] < 1:
            raise ProtocolError("Incompatible SDK protocol")
        self.version = 6 if UINT.unpack(version)[0] >= 6 else 1
        if self.version == 6:
            self.ack(0, 40)

    def send(self, device, command, payload=b""):
        if command == SET_DIRECT:
            self.direct_device = device
        self.sock.settimeout(remaining(self.deadline))
        self.sock.sendall(HEADER.pack(b"ORGB", device, command, len(payload)) + payload)

    def packet(self, device, expected):
        while True:
            magic, index, reply, size = HEADER.unpack(receive(self.sock, HEADER.size, self.deadline))
            if magic != b"ORGB" or size > MAX_PACKET:
                raise ProtocolError("Invalid SDK packet")
            data = receive(self.sock, size, self.deadline)
            if reply == 51 and index == 0:  # server name sent during v6 negotiation
                continue
            if reply == SIGNAL_UPDATE:
                # v6 broadcasts these independently, including to the client that wrote.
                # The command still requires its own ACK and a fresh controller read.
                event = Reader(data)
                if event.u32() != len(data):
                    raise ProtocolError("Invalid SDK notification")
                reason = event.u32()
                if reason == 0:  # UPDATELEDS, for any controller
                    count = event.u16()
                    if len(data) != 10 + 4 * count:
                        raise ProtocolError("Invalid SDK color notification")
                    continue
                if reason == 1 and index == self.direct_device:  # UPDATEMODE from SetCustomMode
                    continue
                raise ZoneConflict("Конфигурация OpenRGB изменилась. Обновите список зон.")
            if reply in (100, 101, 102, 103):
                raise ZoneConflict("Список устройств OpenRGB меняется. Обновите зоны.")
            if reply != expected or index != device:
                raise ProtocolError("Unexpected SDK response")
            return data

    def ack(self, device, command):
        payload = self.packet(device, 10)
        if len(payload) != ACK.size or ACK.unpack(payload) != (command, 0):
            raise ProtocolError("OpenRGB did not acknowledge the command")

    def query(self, device, command, payload=b""):
        self.send(device, command, payload)
        data = self.packet(device, command)
        if self.version == 6:
            self.ack(device, command)
        return data

    def controller(self, device):
        # For v6 the server uses the negotiated format. Earlier servers accept an explicit v1 layout.
        payload = self.query(device, 1, b"" if self.version == 6 else UINT.pack(1))
        return read_controller(payload, self.version, device)

    def inventory(self):
        ids = Reader(self.query(0, 0))
        count = ids.u32()
        if count > 64:
            raise ProtocolError("Unexpected controller count")
        devices = [ids.u32() for _ in range(count)] if self.version == 6 else list(range(count))
        if ids.pos != len(ids.data) or len(set(devices)) != count:
            raise ProtocolError("Invalid controller ID list")
        return {device: model for device in devices if (model := self.controller(device)) is not None}


@contextmanager
def connection():
    deadline = time.monotonic() + 4
    with socket.create_connection(ADDRESS, timeout=remaining(deadline)) as sock:
        yield Session(sock, deadline)


def read_inventory():
    with connection() as sdk:
        return list(sdk.inventory().values())


def change_zone(target, color=None):
    """None explicitly selects Direct mode for the target's lighting controller."""
    if not isinstance(target, str) or not re.fullmatch(r'[0-9a-f]{64}', target):
        raise ValueError("Некорректная зона OpenRGB")
    if color is not None and (not isinstance(color, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', color)):
        raise ValueError("Некорректный цвет RGB")
    if not WRITE_LOCK.acquire(timeout=2):
        raise ZoneConflict("Другая команда подсветки ещё выполняется.")
    try:
        with connection() as sdk:
            for device, model in sdk.inventory().items():
                for index, zone in enumerate(model["zones"]):
                    if zone.get("target") == target:
                        return change_connected_zone(sdk, device, model, index, target, color)
            raise ZoneConflict("Зона изменилась или недоступна для управления. Обновите список.")
    finally:
        WRITE_LOCK.release()


def change_connected_zone(sdk, device, model, index, target, color):
    if sdk.version != 6:
        raise ZoneConflict("Для изменения подсветки требуется протокол OpenRGB 6.")
    if color is None:
        if not model["direct"]:
            sdk.send(device, SET_DIRECT)
            sdk.ack(device, SET_DIRECT)
    else:
        if not model["direct"]:
            raise ZoneConflict("Сначала включите Direct для этого контроллера подсветки.")
        count = model["zones"][index]["leds"]
        rgb = bytes.fromhex(color[1:]) + b'\x00'
        payload = struct.pack("<IIH", 10 + 4 * count, index, count) + rgb * count
        sdk.send(device, UPDATE_ZONE, payload)
        sdk.ack(device, UPDATE_ZONE)
    current = sdk.controller(device)
    if current and current["direct"]:
        for zone in current["zones"]:
            if zone.get("target") == target and (color is None or zone["color"] == color.upper()):
                return {"zone": zone["name"], "color": zone["color"], "mode": current["mode"]}
    raise ZoneConflict("OpenRGB не подтвердил новое состояние зоны. Обновите список.")
