# Controlled activation preparation — 2026-11-15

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
