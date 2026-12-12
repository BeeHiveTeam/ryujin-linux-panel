"""Firmware/configuration profiles from the user's diagnostic on 2026-11-15."""
import re
from hardware import AURA_ID, LCD_ID

AURA_FIRMWARE = 'AULA3-6K75-0214'
LCD_FIRMWARE = 'AURJ1-S750-0104'
AURA_CONFIG = bytes.fromhex(
    '101f040183080b3c00010000783c00010000783c00010000783c00010d0301f400000000000000000000000000000000000000000000000000000000')


def decode_firmware(device_id, response):
    if len(response) < 18 or response[:2] != b'\xec\x02':
        raise ValueError('Invalid firmware response')
    offset = 3 if device_id == LCD_ID and response[2] == 0 else 2
    raw = response[offset:].split(b'\0', 1)[0]
    pattern = rb'AURJ1-[A-Z0-9]+-[0-9]+' if device_id == LCD_ID else rb'AULA3-[A-Z0-9]+-[0-9]+'
    if device_id not in (AURA_ID, LCD_ID) or not re.fullmatch(pattern, raw):
        raise ValueError('Unrecognized firmware encoding')
    return raw.decode('ascii')


def verify_profile(device_id, firmware_reply, config_reply=None):
    if device_id == LCD_ID and (len(firmware_reply) != 65 or firmware_reply[2] != 0):
        raise ValueError('Incomplete Ryujin firmware report')
    firmware = decode_firmware(device_id, firmware_reply)
    expected = LCD_FIRMWARE if device_id == LCD_ID else AURA_FIRMWARE
    if firmware != expected:
        raise ValueError('Firmware differs from reviewed device profile')
    if device_id == AURA_ID:
        if config_reply is None or config_reply[:2] != b'\xec\x30' or config_reply[4:64] != AURA_CONFIG:
            raise ValueError('Aura configuration differs from reviewed profile')
    return firmware


def build_plan(action, color='202020'):
    """Pure construction. No device access. Only a small finite command surface."""
    if action == 'lcd-animation-1':
        return LCD_ID, [bytes.fromhex('ec5d000114000005'), bytes.fromhex('ec51140000')]
    if action == 'aura-off':
        return AURA_ID, [bytes((0xec, 0x35, channel, 0, 0, 0)) for channel in range(5)]
    if action == 'aura-color':
        if not isinstance(color, str) or not re.fullmatch('[0-9a-fA-F]{6}', color):
            raise ValueError('Color must be RRGGBB')
        # OpenRGB handles total_leds < rgb_headers by treating rgb_headers as 0.
        # Our exact profile has one fixed LED and ARGB effect channels 1..4.
        return AURA_ID, [bytes.fromhex('ec35000000ff'), bytes.fromhex('ec40840001') + bytes.fromhex(color)]
    raise ValueError('Action not reviewed')


def validate_trial_packet(device_id, packet):
    data = bytes(packet)
    if device_id == LCD_ID:
        valid = data in build_plan('lcd-animation-1')[1]
    elif device_id == AURA_ID:
        valid = data in build_plan('aura-off')[1] or data == bytes.fromhex('ec35000000ff')
        valid |= len(data) == 8 and data[:5] == bytes.fromhex('ec40840001')
    else:
        valid = False
    if not valid:
        raise ValueError('Packet outside the pinned trial allowlist')
    return data.ljust(65, b'\0')
