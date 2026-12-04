# Pinned manual trials — 2026-11-15

User diagnostic: Aura AULA3-6K75-0214; LCD AURJ1-S750-0104 (LCD firmware begins
at response offset 3, after a zero status byte). Aura table is exactly pinned in
device_profiles.py. OpenRGB treats raw total LEDs 1 < raw RGB headers 3 as zero
RGB headers for mapping. This yields one fixed LED on effect channel 0/direct
channel 4 and ARGB effect channels 1..4. It does not detect attached strips/RAM.

control_trial.py is a separate manual diagnostic action, NOT web-panel enablement.
Default invocation is a dry run and opens no device. --apply rechecks firmware,
configuration, character-device identity and telemetry, then sends only a finite
allowlist of exact packets. flock prevents concurrent instances of this tool;
it cannot exclude uncooperative third-party drivers. Existing kernel driver stays
bound. No kernel cooling commands are sent. No USB reset, flash commit, media
upload, driver detach, startup replay or automatic retries.

Commands (each a separate trial; review output before continuing):
  python3 ~/ryujin-panel/control_trial.py aura-color
  sudo python3 ~/ryujin-panel/control_trial.py aura-color --color 202020 --apply
  sudo python3 ~/ryujin-panel/control_trial.py lcd-animation-1 --apply
Optional board/ARGB off:
  sudo python3 ~/ryujin-panel/control_trial.py aura-off --apply

Aura colour addresses only the single fixed zone. Aura Off addresses all five
reported effect channels. It does not cover RAM or the PC's power-off lighting.
The old state is unknown: no claim of automatic rollback or restoration is made.
LCD trial selects firmware animation 1 without EC5C, uploads or unknown settings.
It may not wake an LCD previously disabled by its settings; do not compensate
with guessed enable packets. Full LCD off remains blocked.

The two-second post-check and immediate pre-checks only detect some telemetry
problems; they do not prove physical display correctness or all hardware safety.
LCD matching ACK and Aura transport success are explicitly distinguished.
Panel remains write-blocked and unprivileged. Existing udev permissions unchanged.
