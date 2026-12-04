#!/bin/bash
# Install persistent permissions once as the user running the SDK.
set -euo pipefail
group=$(id -gn)
if [[ $(id -u) == 0 || $group != "$(id -un)" || ! $group =~ ^[a-z_][a-z0-9_-]*$ ]]; then
    echo "Run as the panel user with a matching private primary group." >&2
    exit 1
fi

project=$(cd -- "$(dirname -- "$0")/.." && pwd)
umask 077
scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/99-ryujin-openrgb.rules" "$scratch/nodes"; rmdir -- "$scratch"' EXIT
rules="$scratch/99-ryujin-openrgb.rules"
python3 "$project/rgb_discovery.py" rules "$group" > "$rules"
python3 "$project/rgb_discovery.py" nodes > "$scratch/nodes"
udevadm verify "$rules"
sudo install -o root -g root -m 0644 "$rules" /etc/udev/rules.d/99-ryujin-openrgb.rules
sudo udevadm control --reload-rules
while IFS= read -r node; do
    [[ -e "$node" ]] && sudo udevadm trigger --action=change "$(readlink -f "$node")"
done < "$scratch/nodes"
sudo udevadm settle --timeout=10
while IFS= read -r node; do
    [[ ! -e "$node" ]] && continue
    if [[ ! -r /dev/${node##*/} || ! -w /dev/${node##*/} ]]; then
        echo "Missing OpenRGB access to /dev/${node##*/}." >&2
        exit 1
    fi
done < "$scratch/nodes"
systemctl --user restart openrgb-sdk.service
echo 'OpenRGB motherboard and memory permissions applied.'
