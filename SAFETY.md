# Ryujin panel safety review — 2026-11-15

## Current release
The panel reads sensors through Linux hwmon. Its general HID transport blocks writes in `hardware.require_hardware_writes()`. The optional system socket provides `read`, `off` and `on` to the panel account. An unprivileged service has access to the Ryujin II LCD HID interface. No command in this service sets a fan or pump speed.

For firmware `AURJ1-S750-0104`, the service obtains two matching 65-byte settings responses under an exclusive lock. An explicit off request can send one captured SET only from the exact reference profile, after reading cooling telemetry. It reads the firmware and settings again after the attempt, including when an ACK is lost. Changed standby fields, unsupported firmware and inconsistent responses block further writes. The observed post-off profile and the requested off profile are both idempotent. Settings readback cannot measure panel illumination.

An explicit `on` request from either recognized off profile restores the exact pre-off settings with one EC5C SET. Two fresh GETs must then match the original settings. With the original profile present, the service selects firmware animation 0 using the two fixed display reports from the manual animation trial, waiting for each acknowledgement. Re-selecting the stock animation while already in the original power profile skips the power SET. An incomplete scene change is reported separately so the user can read the settings and retry explicitly. Opening the panel or starting the socket only permits reads until a control is used.

Lighting uses a separate connection to the loopback OpenRGB SDK. A user action can set a solid color or black on one recognized motherboard or memory zone. The backend checks the controller identity, zone layout, LED count and per-LED Direct mode before writing and reads back the SDK state. A separate action can switch an eligible lighting controller into Direct mode. Refresh and startup only read inventory. The panel exposes no OpenRGB save, resize or full-device write operation. The Kingston Fury DDR5 driver writes its cached colors to all installed modules on a zone update. On first use these cached colors can differ from the physical factory effect.

## Manual PWM

The supplied service has no enabled channels. Without explicit startup options, even a direct POST to `/api/cooling` fails before device lookup. Drafts are local to the browser. Startup, restoring drafts, polling and reconnection never send a PWM command.

The experimental backend uses the [Linux hwmon driver](https://docs.kernel.org/hwmon/asus_rog_ryujin.html) for a single Ryujin II (0b05:1988). It requires both an explicit `--manual-pwm-min CHANNEL=PERCENT` argument per permitted channel (pump, internal, radiator) and separate OS write permission to the corresponding attribute. No service, installer or udev rule here grants those permissions. Keep the service unprivileged and accessible only to trusted local users. Confirmation in the UI is not authentication.

The percentage is a site-specific validated minimum, not a recommended operating value. Do not opt in without validating cooling under sustained load, checking compatibility and arranging independent thermal protection. Fixed settings have no automatic rollback or active thermal supervision. The temperature checks use the existing trial limits and cannot guarantee cooling under future loads. One explicit request checks the last sample, identity, current readings and PWM, writes one attribute and checks its reported duty once. Missing readback leaves the state uncertain. No retry is attempted. Tests use synthetic files only.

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
The LCD ec 5c packet replaces multiple settings, including unknown fields. The dedicated service accepts only the captured profiles and the fixed stock animation. Direct HID Aura channel mapping still needs physical confirmation. SDK readback verifies the controller's cached colors. Visible output needs independent observation.

## Validation
Run `python3 -m unittest discover -s . -p 'test_*.py'` from this directory. Tests use mocks/loopback, not physical USB. Syntax-check extracted UI JavaScript with Node. No host reboot is required. Future release must preserve the write block until protocol and physical behavior are validated; do not simply remove it to enable buttons.
