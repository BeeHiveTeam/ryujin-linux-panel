# Ryujin panel safety review — 2026-11-15

## Current release
Read-only hardware mode. `hardware.require_hardware_writes()` unconditionally raises before opening a writable device and again before os.write. There is no HTTP or environment override. LCD/Aura buttons remain in the interface but are disabled. Sensor reads use Linux hwmon files only. No PWM, fan, pump, firmware, USB reset, driver unbind or bulk-upload operations are performed.

## Structure
- panel.py: HTTP handling, telemetry history, experimental scene orchestration and profile storage.
- hardware.py: USB identity discovery, transport and unconditional write blockade.
- telemetry.py: read-only hwmon sampling.
- validation.py: strict input schemas, mode and text checks.
- index.html: UI and previews.
- test_lcd.py: simulated protocol orchestration; not evidence of physical display correctness.
- test_safety.py: blocked writes, input rejection, failure state, startup and HTTP tests.

## Fixed findings
- User text was modified outside the LCD transaction lock. Validation and changes now occur inside the transaction, with previous text restored on failure.
- Failed/partial transactions could retain an active mode; errors now clear it.
- Saved profiles were replayed on startup. Replay is disabled; profile remains intact.
- No transport-level write gate. Added a gate independent of USB device permissions.
- Profile temporary file was predictable and permissions set after creation. Uses exclusive mkstemp and atomic replace.
- Request validation admitted ambiguous fields. Strict schema rejects them before device access.
- HTTP worker count and request reads were unbounded. Eight workers maximum, five-second socket timeout, 1024-byte JSON limit.

## Unverified hardware behavior
The LCD ec 5c packet replaces multiple settings; unknown/current fields are not preserved. Do not enable this code for production until actual firmware-specific readback or a validated capture is available. HID acknowledgments prove a matching response, not visible output or cooling independence. Earlier six tests only checked mocked commands, not hardware safety. Aura Off channel mapping also needs physical confirmation. RAM is not supported.

## Validation
Run `python3 -m unittest discover -s . -p 'test_*.py'` from this directory. Tests use mocks/loopback, not physical USB. Syntax-check extracted UI JavaScript with Node. No host reboot is required. Future release must preserve the write block until protocol and physical behavior are validated; do not simply remove it to enable buttons.
