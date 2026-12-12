"""Build the architecture-independent, non-autostarting Debian package on Linux."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.1.0~beta"
NAME = "ryujin-panel"
FILES = """panel.py cooling.py telemetry.py history_store.py workload.py hardware.py
host_inventory.py hardware_catalog.json openrgb_inventory.py lcd_power.py validation.py
index.html i18n.js panel.css""".split()


def build():
    dest = ROOT / "dist" / f"{NAME}_{VERSION.replace('~','-')}_all.deb"
    dest.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        app = root / "usr/lib" / NAME
        docs = root / "usr/share/doc" / NAME
        bin_dir = root / "usr/bin"
        for directory in (root / "DEBIAN", app, docs, bin_dir):
            directory.mkdir(parents=True, exist_ok=True)
        for file in FILES:
            shutil.copyfile(ROOT / file, app / file)
        for file in ["README.md", "README.ru.md", "SAFETY.md", "THIRD_PARTY.md", "LICENSE"]:
            shutil.copyfile(ROOT / file, docs / file)
        shutil.copytree(ROOT / "LICENSES", docs / "LICENSES")
        (docs / "copyright").write_text((ROOT / "LICENSE").read_text() + "\n" +
                                         (ROOT / "THIRD_PARTY.md").read_text(), encoding="utf-8")
        (root / "DEBIAN/control").write_text(f"""Package: {NAME}
Version: {VERSION}
Architecture: all
Maintainer: BeeHiveTeam <BeeHiveTeam@users.noreply.github.com>
Section: utils
Priority: optional
Depends: python3 (>= 3.10)
Homepage: https://github.com/BeeHiveTeam/ryujin-linux-panel
Description: Local Linux dashboard for ASUS ROG Ryujin II
 Inspect sensor history, CPU peaks and cooling, with optional LCD and
 OpenRGB support. Start ryujin-panel as an unprivileged user.
""")
        (bin_dir / NAME).write_text("""#!/bin/sh
exec /usr/bin/python3 -EsB /usr/lib/ryujin-panel/panel.py "$@"
""")
        for path in [root, *root.rglob("*")]:
            path.chmod(0o755 if path.is_dir() or path == bin_dir / NAME else 0o644)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(root), str(dest)],
                       check=True, env={**os.environ, "SOURCE_DATE_EPOCH":"1797033600"})
    return dest


if __name__ == "__main__":
    print(build())
