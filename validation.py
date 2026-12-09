"""Strict API validation, independent of USB access."""
import re


def validate_lcd(mode, text):
    if not ((type(mode) is int and 0 <= mode <= 2) or
            (type(mode) is str and mode in ('off', 'monitor', 'clock', 'text'))):
        raise ValueError('Неизвестный режим LCD')
    if not isinstance(text, str) or not 1 <= len(text) <= 96 or any(not 32 <= ord(c) <= 126 for c in text):
        raise ValueError('Текст: 1–96 печатных символов ASCII')


def parse_request(path, data):
    if not isinstance(data, dict):
        raise ValueError('Ожидается объект JSON')
    if path in ('/api/openrgb/zone', '/api/openrgb/direct'):
        fields = {'target', 'color'} if path.endswith('/zone') else {'target'}
        if set(data) != fields or not isinstance(data['target'], str) or not re.fullmatch('[0-9a-f]{64}', data['target']):
            raise ValueError('Некорректная зона OpenRGB')
        if 'color' in fields and (not isinstance(data['color'], str) or not re.fullmatch('#[0-9a-fA-F]{6}', data['color'])):
            raise ValueError('Ожидается цвет в формате #RRGGBB')
        return data['target'], data.get('color')
    if path == '/api/lcd':
        if data == {'mode': 'on'}:
            # Power restoration belongs only to the scoped LCD service.
            return 'on', None
        if set(data) == {'animation'}:
            mode, text = data['animation'], 'RYUJIN II'
            if type(mode) is not int:
                raise ValueError('Номер анимации должен быть целым числом')
        elif set(data) == {'mode', 'text'} and data['mode'] == 'text':
            mode, text = 'text', data['text']
        elif set(data) == {'mode'} and data['mode'] != 'text':
            mode, text = data['mode'], 'RYUJIN II'
            if type(mode) is not str:
                raise ValueError('Режим должен быть строкой')
        else:
            raise ValueError('Некорректные поля LCD')
        validate_lcd(mode, text)
        return mode, text
    if path == '/api/aura':
        if data == {'mode': 'off'}:
            return 'off'
        if set(data) == {'color'} and isinstance(data['color'], str) and re.fullmatch('[0-9a-fA-F]{6}', data['color']):
            return data['color']
        raise ValueError('Ожидается цвет RRGGBB или режим off')
    raise ValueError('Неизвестная операция')
