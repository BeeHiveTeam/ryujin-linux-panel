# Hardware identification and protocol references

## Ubuntu inventory, 2026-12-04

The reference host runs Ubuntu 24.04.5 LTS, kernel `7.0.0-42-generic`. DMI identifies the board as **ASUSTeK ROG CROSSHAIR X670E HERO, Rev 1.xx**. These commands reproduce the board and USB inventory under a regular account.

```sh
cat /sys/class/dmi/id/board_name
lsusb -d 0b05:
```

| Component | Observed on the host | Implication |
|---|---|---|
| Motherboard lighting | `0b05:18f3` AURA LED Controller, HID driver `hid-generic` | OpenRGB registers this VID/PID as **ASUS Aura Motherboard**. The SDK can enumerate the zones exposed by a running OpenRGB server. |
| Cooler | `0b05:1988` ROG RYUJIN II, hwmon driver `rog_ryujin` | Temperature and RPM readings are available through hwmon. The screen has its own USB interfaces, detailed below. |
| Memory and graphics | The DMI cache identifies two Kingston modules as `KF552C40-32`. The PCI display controller is AMD Raphael `1002:164e`. | DMI and PCI identify components. Independent lighting remains unverified until an RGB controller reports a corresponding zone. |

ASUS specifies three physical Addressable Gen 2 headers and one Aura RGB header on this board. A controller channel count does not establish that a strip is attached. The default OpenRGB SDK port (TCP 6742) had no listener during this check. Panel integration should enumerate the existing SDK server's devices, zones and modes before offering controls. [ASUS board specifications](https://rog.asus.com/motherboards/rog-crosshair/rog-crosshair-x670e-hero-model/spec/) · [OpenRGB hardware detector](https://github.com/CalcProgrammer1/OpenRGB/blob/7c0a47cd1f5826359fd044a15f469866e75d5024/Controllers/AsusAuraUSBController/AsusAuraUSBController/AsusAuraUSBControllerDetect.cpp#L154) · [OpenRGB SDK](https://openrgb.org/sdk.html)

The liquidctl Aura driver lists `18f3` with limited validation and supports synchronized hardware effects. Its `initialize` method explicitly ends direct mode. Use an explicit handover of the Aura controller for any fallback. Losing the SDK connection alone does not establish that OpenRGB has released the device. frugalRGB also marks this PID experimental. [liquidctl Aura guide](https://github.com/liquidctl/liquidctl/blob/main/docs/asus-aura-led-guide.md) · [liquidctl Aura implementation](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aura_led.py) · [frugalRGB device list](https://github.com/emaspa/frugalRGB#readme)

### OpenRGB 1.1 deployment and observed zones, 2026-12-04

During the initial reference-host check the user service listened on `127.0.0.1:6742` with two enabled detectors, `ASUS Aura Motherboard` and `Kingston Fury DDR5 DRAM`. The two occupied DIMMs were on PIIX4 SMBus port 0. OpenRGB's own connected client and the running panel's `GET /api/openrgb` returned the following inventory. Current deployments select detectors at startup using `rgb_discovery.py`.

| Controller | SDK zones | Configured LEDs |
|---|---|---|
| ASUS ROG CROSSHAIR X670E HERO | Aura Mainboard | 1 |
| ASUS ROG CROSSHAIR X670E HERO | Addressable RGB Header 1, 2, 3 and 4 | 0 each, SDK reports a configurable range of 0–500 |
| Kingston Fury DDR5 DRAM | Fury Slot 1 and Fury Slot 2 | 12 per zone |

These are logical zone names. The length of a connected strip and the mapping of the four SDK channels to the physical connectors still require independent confirmation. The panel now offers independent color and off controls for the populated onboard and DIMM zones through OpenRGB. The Ryujin HID node retains its original root-only permissions.

### Ryujin II LCD

The following two commands display the cooler and its active interface descriptors without elevated privileges.

```sh
lsusb -d 0b05:1988
usb-devices | awk -v RS='' '/Vendor=0b05[[:space:]]+ProdID=1988/' | grep -E '^[PIE]:'
```

| Interface, alt 0 | OUT | IN | Linux binding at inspection |
|---|---|---|---|
| 0, vendor-specific | `0x01` bulk, 512-byte max packet | `0x81` bulk | No kernel driver bound |
| 1, HID | `0x02` interrupt, 64-byte max packet | `0x82` interrupt | `usbhid`, HID driver `rog_ryujin` |

The cached HID descriptor specifies report ID `0xEC` with 64 payload bytes in each direction (65 bytes including the ID). USB device revision `02.00` comes from the current enumeration. The LCD firmware string `AURJ1-S750-0104` and Aura firmware `AULA3-6K75-0214` come from the earlier [firmware diagnostic](TRIALS.md).

AgentLCD's Windows backend sends one 320 × 240 BGR888 frame (230,400 bytes) to bulk OUT `0x01` and uses HID for display commands. The descriptors match the Linux host. Displaying a frame under Linux still needs a physical test. For a Linux implementation, keep the bound HID driver available for hwmon and access only interface 0 through libusb and the matching hidraw interface for display commands. [AgentLCD Ryujin driver](https://github.com/yuefdev/agent-lcd/blob/f4d9b9bee23a6e6bd8e40b8c42e08b1a73c4cf84/src/drivers/ryujin.rs)

For the firmware's telemetry screen, liquidctl PR #944 builds up to four lines, sets the layout and then selects monitor mode. The author verified the display on Windows with `AURJ1-S750-0104`. The PR was open at inspection. The panel's older mock-tested path writes a settings packet first and enters monitor mode before sending the lines. Keep this distinction when implementing the separate LCD driver. This inventory used existing kernel data and did not exercise USB writes. [liquidctl PR #944](https://github.com/liquidctl/liquidctl/pull/944)

## Controlled activation preparation — 2026-11-15

Historical preparation notes. Later firmware identification and trials are documented in TRIALS.md.

Hardware identities confirmed via sysfs on the reference Linux host:
- Aura USB 0b05:18f3, hid-generic, physical interface input2.
- Ryujin II 0b05:1988, rog_ryujin, physical interface input1.
- Both nodes root-only; no permission changes made.

The panel remains write-blocked. protocol.py is a pure candidate packet validator,
not an enabled transport. probe_devices.py is a separate explicit diagnostic and
allows only EC82 firmware queries and Aura ECB0 configuration queries. These use
HID OUT requests to retrieve information; this is not passive USB capture.

Sources inspected:
https://github.com/CalcProgrammer1/OpenRGB/blob/master/Controllers/AsusAuraUSBController/AsusAuraUSBController/AsusAuraMainboardController.cpp
https://github.com/CalcProgrammer1/OpenRGB/blob/master/Controllers/AsusAuraUSBController/AsusAuraUSBController/AsusAuraUSBController.cpp
https://github.com/zenstrukt/signalrgb-device-plugins/blob/main/docs/ryujin-ii-protocol.md
https://github.com/vladulus/polylux/blob/main/docs/PROJECT_STATE.md

Aura: channel routing depends on AULA3-AR32 versus other firmware and reported
configuration. Need actual firmware/configuration before enabling colour/Off.
LCD: independent source tested AURJ1-S750-0104; actual firmware still unknown.
EC5C whole-settings write remains prohibited. Do not infer unknown fields from
another device. GIF protocols disagree on transfer framing/padding; do not enable
uploads based only on matching USB PID. No flash commits, resets, unbinding or
bulk operations are included in the permitted preparation subset.

Next steps:
1. Run sudo python3 ~/ryujin-panel/probe_devices.py and review JSON.
2. Match firmware/configuration and capture device identity in an explicit profile.
3. Implement enabled transport only for matched identities/firmware and validated
   payloads, with exclusive access, timeout stop and no automatic retry/replay.
4. Test one reversible lighting/display operation at a time, comparing hwmon
   before/after. Acknowledgment does not prove visible output or unchanged cooling.
5. Physical confirmation is required to call display/Off behavior verified.
   Full LCD power-off stays unavailable until its settings protocol is established.

No universal udev permissions or root web server are needed for this diagnostic.
Do not run the web panel as root. The one-shot probe installs nothing.
