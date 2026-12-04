"""Pure protocol validators. Does not grant USB access or enable panel writes."""
from hardware import AURA_ID, LCD_ID

LCD_LAYOUT = bytes.fromhex('ec520003020200000000ffffff00ffffff00ffffff')


def validate_packet(device_id, packet, *, queries_only=False, aura_channels=()):
    data = bytes(packet)
    if len(data) > 65 or len(data) < 2 or data[0] != 0xec:
        raise ValueError('Invalid report framing')
    if device_id not in (LCD_ID, AURA_ID):
        raise ValueError('Unknown device')
    if data == b'\xec\x82' or (device_id == AURA_ID and data == b'\xec\xb0'):
        return data.ljust(65, b'\0')
    if queries_only:
        raise ValueError('Only firmware/configuration queries permitted')
    if device_id == LCD_ID:
        # Intentionally omit ec5c: preserving unverified settings is not possible.
        valid = data in (b'\xec\x51\x21', LCD_LAYOUT)
        valid |= (len(data) == 8 and data[:6] == bytes.fromhex('ec5d00011400') and data[6] < 3 and data[7] == 5)
        valid |= (len(data) == 5 and data[:4] == bytes.fromhex('ec511400') and data[4] < 3)
        if len(data) >= 39 and data[:2] == b'\xec\x53' and data[2] < 4:
            label, value = data[3:39], data[39:]
            try:
                label_text = label.rstrip(b'\0').decode('ascii')
                value_text = value.decode('utf-8')
                valid |= ('\0' not in label_text and all(32 <= ord(c) < 127 for c in label_text)
                          and all(32 <= ord(c) < 127 or c == '℃' for c in value_text))
            except UnicodeError:
                pass
    else:
        valid = (len(data) == 6 and data[:2] == b'\xec\x35' and data[2] in aura_channels
                 and data[3:5] == b'\0\0' and data[5] in (0, 0xff))
        # Direct writes need a configuration-derived LED limit, not yet enabled.
    if not valid:
        raise ValueError('Packet outside reviewed display/lighting subset')
    return data.ljust(65, b'\0')
