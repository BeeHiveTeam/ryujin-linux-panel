#!/bin/bash
# Run as the panel user on the reference X670E HERO. sudo is used only for udev.
set -euo pipefail
shopt -s nullglob
group=$(id -gn)
if [[ $(id -u) == 0 || $group != "$(id -un)" || ! $group =~ ^[a-z_][a-z0-9_-]*$ ]]; then
    echo "Run as the panel user with a matching private primary group." >&2
    exit 1
fi
if [[ $(cat /sys/class/dmi/id/board_name) != 'ROG CROSSHAIR X670E HERO' ]]; then
    echo "This rule is for the ROG CROSSHAIR X670E HERO." >&2
    exit 1
fi

aura=()
for node in /sys/class/hidraw/hidraw*; do
    if grep -qx 'HID_ID=0003:00000B05:000018F3' "$node/device/uevent"; then
        aura+=("$node")
    fi
done
dram=()
for node in /sys/class/i2c-dev/i2c-*; do
    if [[ $(cat "$node/name") == 'SMBus PIIX4 adapter port 0 at '* &&
          $(readlink -f "$node") == */0000:00:14.0/* ]]; then
        dram+=("$node")
    fi
done
if (( ${#aura[@]} != 1 || ${#dram[@]} != 1 )); then
    echo "Expected one Aura HID device and one PIIX4 memory bus. Check sysfs." >&2
    exit 1
fi

umask 077
rules=$(mktemp --suffix=.rules)
trap 'rm -f -- "$rules"' EXIT
cat >"$rules" <<EOF
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="18f3", GROUP:="$group", MODE:="0660"
SUBSYSTEM=="i2c-dev", KERNEL=="i2c-*", KERNELS=="0000:00:14.0", ATTR{name}=="SMBus PIIX4 adapter port 0 at *", GROUP:="$group", MODE:="0660"
EOF
udevadm verify "$rules"
sudo install -o root -g root -m 0644 "$rules" /etc/udev/rules.d/99-ryujin-openrgb.rules
sudo udevadm control --reload-rules
for node in "${aura[0]}" "${dram[0]}"; do
    sudo udevadm trigger --action=change "$(readlink -f "$node")"
done
sudo udevadm settle --timeout=10
for node in "${aura[0]}" "${dram[0]}"; do
    if [[ ! -r /dev/${node##*/} || ! -w /dev/${node##*/} ]]; then
        echo "Missing read/write access to /dev/${node##*/}." >&2
        exit 1
    fi
done
systemctl --user restart openrgb-sdk.service
echo 'OpenRGB device permissions applied. SDK restarted.'
