# Ryujin Linux Panel

[Русский](README.ru.md) · [v0.1.0-beta](https://github.com/BeeHiveTeam/ryujin-linux-panel/releases/tag/v0.1.0-beta) · [Download offline demo](https://github.com/BeeHiveTeam/ryujin-linux-panel/releases/download/v0.1.0-beta/ryujin-demo.html) · [Safety](SAFETY.md)

A local web panel for the ASUS ROG Ryujin II 360 on Linux. Inspect cooling at CPU temperature peaks, control individual lighting zones through OpenRGB and switch the Ryujin display off or restore its stock animation. Cooling is read-only by default.

![Ryujin Panel showing CPU and coolant temperatures, RPM and PWM across several simulated load spikes](docs/images/overview.png)

**Try it without hardware.** Download the HTML demo above and open it in a browser. Select **24 hours → Choose a CPU peak** to compare a simulated workload with the cooling response. Try changing a lighting zone or a PWM value. Everything runs in the browser, including the simulated controls. The screenshots use demo data.

| Cooling channels | OpenRGB zones |
| --- | --- |
| ![PWM drafts](docs/images/cooling.png) | ![Zone controls](docs/images/lighting.png) |

## Install on Ubuntu 24.04

Download [the Debian package](https://github.com/BeeHiveTeam/ryujin-linux-panel/releases/download/v0.1.0-beta/ryujin-panel_0.1.0-beta_all.deb) and [SHA256SUMS](https://github.com/BeeHiveTeam/ryujin-linux-panel/releases/download/v0.1.0-beta/SHA256SUMS) into the same empty directory. In that directory, verify the package and install it.

```sh
sha256sum --check --ignore-missing SHA256SUMS && sudo apt install ./ryujin-panel_0.1.0-beta_all.deb
```

Run `ryujin-panel` as your regular user and open [127.0.0.1:18765](http://127.0.0.1:18765/). The package installs no background service or hardware permissions. For optional integrations and login startup use the source checkout below. Run one instance at a time. Install a newer package the same way after stopping the panel. Remove it with `sudo apt remove ryujin-panel`. This keeps your user data.

## Run from source

On the Linux host, run the following as your regular user. The monitoring panel uses Python 3.10 or later and its standard library.

```sh
git clone --branch v0.1.0-beta --depth 1 https://github.com/BeeHiveTeam/ryujin-linux-panel.git ~/ryujin-panel
cd ~/ryujin-panel
python3 panel.py
```

Open [the panel on this computer](http://127.0.0.1:18765/). Use the language selector in the top bar to switch between **English** and **Русский**. On a first visit the panel uses a supported browser language and falls back to English. It remembers your choice in this browser. You can also bookmark a specific section and language, for example `/?lang=en#lcd`.

The HTTP server listens on loopback. For a remote Linux host, run this command on your laptop, replacing `USER@HOST` with your SSH destination. Keep the SSH session open, then open the same local address in your browser.

```sh
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 -L 127.0.0.1:18765:127.0.0.1:18765 USER@HOST
```

If port 18765 is busy on the laptop, use `-L 127.0.0.1:28765:127.0.0.1:18765` and open [the alternate local address](http://127.0.0.1:28765/). SSH provides access control for remote use. The web panel itself has no login.

## Monitoring and hardware

| Section | What you can do |
| --- | --- |
| Overview | Read CPU and coolant temperatures, pump and fan RPM, and the reported PWM duty cycles. Select a CPU peak to inspect the original samples and recorded process and VM activity. Export an interval or a full day as CSV. |
| Cooling | Compare measured PWM and RPM with a fixed PWM draft for the pump, internal fan and shared radiator controller. Saving a draft only changes browser storage. The [experimental manual backend](SAFETY.md#manual-pwm) is disabled in the supplied service. |
| Hardware | View the board, memory modules, detected USB coolers, their drivers and the sensor channels Linux actually exposes. |
| LCD display | Read the Ryujin II power profile, turn the screen off or request the built-in animation. Prepare images, GIFs and slideshows in a browser preview. |
| Lighting | Set a solid color or turn off a populated motherboard or memory zone when the local OpenRGB controller supports Direct mode. |

The reference system runs Ubuntu 24.04 with the `rog_ryujin` and `k10temp` hwmon drivers. Other systems may expose a different set of readings. A dash means no reading was available. USB identification can recognize a cooler even when the kernel exposes no measurements. [Hardware inventory](ACTIVATION.md) · [Linux Ryujin hwmon driver](https://docs.kernel.org/hwmon/asus_rog_ryujin.html)

The panel samples about every five seconds and keeps 24 hours of history in `$XDG_STATE_HOME/ryujin-panel/telemetry.sqlite3`, normally `~/.local/state/ryujin-panel/telemetry.sqlite3`. Recording continues while the service runs, including with the browser closed. Select **24 hours → Choose a CPU peak** to see temperatures, RPM, PWM and up to eight processes and eight visible VMs for an interval. CPU shares use the host’s total logical CPU capacity. A process may exit between samples. Chart times are local and CSV timestamps use UTC.

## LCD power and previews

For physical power controls on the Ryujin II with firmware `AURJ1-S750-0104`, install the optional system socket once from the project directory. The installer uses sudo. The web panel runs under your regular account.

```sh
bash deploy/enable-lcd-power.sh
```

In **LCD display → Display power**, the panel reads the controller on entry, every 30 seconds while visible, and on **Refresh state**. **Turn LCD off** sends the fixed off command from the recognized original profile. **Turn LCD on** restores the saved power settings, verifies them with two reads and selects the first built-in animation. With the original power settings already present, **Restore stock animation** sends only the animation selection. An unknown profile disables the controls. The reported state reflects the controller settings. Actual illumination and the image on the physical display require visual confirmation. To update the helper code in an existing installation, run `bash deploy/enable-lcd-power.sh --update-helper`.

Images and GIFs in the layout editor stay in this browser’s IndexedDB. A slideshow supports up to ten images of up to 10 MiB each, with a 30 MiB total limit. Preview files are local to the browser profile and panel address. Switching language at the same address keeps the library.

## OpenRGB lighting

If an OpenRGB SDK server already listens on `127.0.0.1:6742`, open **Lighting → Refresh zones**. Zone writes require SDK protocol 6. The panel verifies the device and LED layout before a change and reads back the SDK state afterwards. The Kingston Fury DDR5 driver writes its cached colors to all installed modules on the first update, which can replace the factory lighting effect. [Kingston driver](https://github.com/CalcProgrammer1/OpenRGB/blob/8e16de27858cf2be6af54a33ce003df74cb9fd3e/Controllers/KingstonFuryDRAMController/RGBController_KingstonFuryDRAM.cpp)

For a new installation on Ubuntu x86-64, the supplied user service expects the pinned OpenRGB 1.1 AppImage extracted under `~/.local/opt/ryujin-openrgb/1.1`. Copy the following commands on that host to verify the download and install the optional service.

```sh
(
  set -eu
  umask 077
  dest="$HOME/.local/opt/ryujin-openrgb/1.1"
  mkdir -p "$dest"
  cd "$dest"
  test ! -e squashfs-root
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  cd "$tmp"
  curl -fL -o OpenRGB.AppImage https://github.com/CalcProgrammer1/OpenRGB/releases/download/release_1.1/OpenRGB_1.1_x86_64_8e16de2.AppImage
  echo 'd556c2273b0ef863dbee7ffdb438304b382add5d685c93c60758b42de3b0268d  OpenRGB.AppImage' | sha256sum -c -
  chmod 700 OpenRGB.AppImage
  ./OpenRGB.AppImage --appimage-extract >/dev/null
  mv -T squashfs-root "$dest/squashfs-root"
)
```

```sh
install -Dm600 ~/ryujin-panel/deploy/openrgb-sdk.service ~/.config/systemd/user/openrgb-sdk.service
systemctl --user daemon-reload
systemctl --user enable --now openrgb-sdk.service
bash ~/ryujin-panel/deploy/enable-openrgb-access.sh
```

Run the access script under the panel user with a matching private primary group. It uses sudo to install udev rules for recognized motherboard HID devices and matching Intel I801 or AMD PIIX4 memory-bus adapters. Permissions cover the matching SMBus. Detection uses the bundled device registry and local hardware information. The two-module Kingston black-at-boot unit is an optional reference-host configuration.

## Start the panel at login

The supplied user unit expects the repository at `~/ryujin-panel`. After the manual test, stop the foreground panel with Ctrl+C and run the following.

```sh
mkdir -p ~/.config/systemd/user
cp deploy/ryujin-panel.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ryujin-panel.service
```

To start user services at boot before login, an administrator can enable lingering for the panel account with `sudo loginctl enable-linger "$USER"`.

## Tests and license

Run the Linux tests from the project directory.

```sh
python3 -m unittest discover -s . -p 'test_*.py'
```

The tests simulate hardware I/O and use a temporary loopback HTTP port. With Node.js, Playwright Core (`playwright-core`) and Google Chrome available, run the browser checks from the same directory.

```sh
python3 tools/build_demo.py
node --test tools/test_*.cjs
```

The optional diagnostic utilities `probe_devices.py` and `control_trial.py` are separate from normal installation. [Safety notes](SAFETY.md) · [Hardware trials](TRIALS.md)

BeeHiveTeam’s original code and documentation are available under the [MIT License](LICENSE). Third-party device tables and protocol references retain their upstream notices. [Third-party notices](THIRD_PARTY.md)
