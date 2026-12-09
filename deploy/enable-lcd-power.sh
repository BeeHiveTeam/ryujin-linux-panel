#!/bin/bash
# Run once as the user of the web panel. The socket accepts only read and off.
set -euo pipefail
project=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
if (( EUID != 0 )); then
    exec sudo -- /bin/bash "$project/deploy/enable-lcd-power.sh" "$(id -un)"
fi
operator=${1:-${SUDO_USER:-}}
if [[ ! $operator =~ ^[a-z_][a-z0-9_-]*$ ]] || ! uid=$(id -u "$operator") || [[ $uid == 0 ]]; then
    echo "Specify the non-root Linux account that runs the web panel." >&2
    exit 1
fi
umask 077
scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/ryujin-panel-lcd.socket"; rmdir -- "$scratch"' EXIT
sed "s/^SocketUser=@PANEL_USER@$/SocketUser=$operator/" "$project/deploy/ryujin-panel-lcd.socket.in" > "$scratch/ryujin-panel-lcd.socket"
groupadd --system --force ryujin-panel-lcd
rules=99-ryujin-panel-lcd.rules
if udevadm help | grep -qw verify; then udevadm verify "$project/deploy/$rules"; fi
install -d -o root -g root -m 0755 /usr/local/lib/ryujin-panel-lcd
install -o root -g root -m 0644 "$project/lcd_power.py" "$project/telemetry.py" /usr/local/lib/ryujin-panel-lcd/
install -o root -g root -m 0644 "$project/deploy/$rules" "/etc/udev/rules.d/$rules"
install -o root -g root -m 0644 "$scratch/ryujin-panel-lcd.socket" "$project/deploy/ryujin-panel-lcd@.service" /etc/systemd/system/
udevadm control --reload-rules
for node in /sys/class/hidraw/hidraw*; do
    [[ -e "$node/device/uevent" ]] || continue
    grep -Fxq 'HID_ID=0003:00000B05:00001988' "$node/device/uevent" || continue
    parent=$(readlink -f "$node/device")
    while [[ $parent == /sys/* && ! -f $parent/bInterfaceNumber ]]; do parent=${parent%/*}; done
    [[ -f $parent/bInterfaceNumber && $(<"$parent/bInterfaceNumber") == 01 ]] || continue
    udevadm trigger --action=change "$(readlink -f "$node")"
    udevadm settle --timeout=10
    if [[ $(stat -c '%G:%a' "/dev/${node##*/}") != ryujin-panel-lcd:660 ]]; then
        echo "The LCD interface did not receive the dedicated device permissions." >&2
        exit 1
    fi
done
systemctl daemon-reload
systemctl enable ryujin-panel-lcd.socket
systemctl restart ryujin-panel-lcd.socket
systemctl is-active --quiet ryujin-panel-lcd.socket
printf 'LCD socket ready for %s.\n' "$operator"
