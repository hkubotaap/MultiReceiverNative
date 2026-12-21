# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Build the C port and copy the ambe2 package into the STD-T98 app's vendor dir.

    python tools/sync_to_app.py [APP_DIR]

APP_DIR may also be supplied through AMBE2_APP_DIR. The app imports the
copy (app/vendor/ambe2), so run this after editing the reference decoder here to
propagate the change into the app. The package, the C source and build scripts
(vendor/c, vendor/tools) and LICENSE/NOTICE.md are copied; __pycache__ is skipped.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PKG_FILES = ("__init__.py", "__main__.py", "_tables.py", "bitio.py", "decoder.py", "fast.py",
             "encoder.py", "encoder_cli.py")
# Shipped beside the binary so the app carries the DLL's corresponding source (GPL-3.0-only).
SOURCE_FILES = (("c", ("ambe2.c", "ambe2.h", "ambe2_tables.h")),
                ("tools", ("build_c.py", "gen_c_tables.py", "sync_to_app.py")))
LICENSE_FILES = ("LICENSE", "NOTICE.md")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app_dir", nargs="?", default=os.environ.get("AMBE2_APP_DIR"),
                        help="receiver app directory (or set AMBE2_APP_DIR)")
    parser.add_argument("--cc", type=Path, help="C compiler passed to build_c.py")
    args = parser.parse_args()
    if not args.app_dir:
        parser.error("specify APP_DIR or set AMBE2_APP_DIR")
    app = Path(args.app_dir).expanduser()
    if not app.is_dir():
        sys.exit(f"app dir not found: {app}")
    wrapper = (ROOT / "ambe2" / "fast.py").read_text(encoding="utf-8")
    if "class PhaseDecoder" not in wrapper or "def decode_playback" not in wrapper:
        sys.exit("Merge the phase/playback improvements before syncing this source tree.")
    suffix = ".dll" if os.name == "nt" else ".so"
    dlls = [ROOT / "ambe2" / (name + suffix) for name in ("_ambe2cshelf", "_ambe2phaseshelf")]
    sources = {str(Path("c") / name): hashlib.sha256((ROOT / "c" / name).read_bytes()).hexdigest()
               for name in ("ambe2.c", "ambe2.h", "ambe2_tables.h")}

    def current(dll):
        try:
            manifest = json.loads(dll.with_suffix(".build.json").read_text(encoding="utf-8"))
            return (manifest["sources_sha256"] == sources and
                    manifest["dll_sha256"] == hashlib.sha256(dll.read_bytes()).hexdigest())
        except (OSError, ValueError, KeyError):
            return False

    if not all(current(dll) for dll in dlls):
        command = [sys.executable, str(HERE / "build_c.py"), "--variant", "all"]
        if args.cc:
            command += ["--cc", str(args.cc)]
        subprocess.run(command, check=True)
    dst = app / "vendor" / "ambe2"
    dst.mkdir(parents=True, exist_ok=True)
    binaries = tuple(p.name for dll in dlls for p in (dll, dll.with_suffix(".build.json")))
    # Copy binaries before wrappers, so a DLL locked by the receiver stops the
    # sync before Python files are upgraded to an incompatible native API.
    for name in binaries + PKG_FILES:
        shutil.copy2(ROOT / "ambe2" / name, dst / name)
    for folder, names in SOURCE_FILES:
        (app / "vendor" / folder).mkdir(parents=True, exist_ok=True)
        for name in names:
            shutil.copy2(ROOT / folder / name, app / "vendor" / folder / name)
    for name in LICENSE_FILES:
        shutil.copy2(ROOT.parent / name, app / "vendor" / name)
    shutil.copy2(ROOT / "HIGH_BAND_SHELF.md", app / "vendor" / "HIGH_BAND_SHELF.md")
    (app / "vendor" / "__init__.py").write_text("", encoding="utf-8")
    sys.path.insert(0, str(ROOT))
    import ambe2._tables as tables  # noqa: E402
    print(f"synced ambe2 -> {dst} (spec {tables.SPEC_SHA256[:12]})")


if __name__ == "__main__":
    main()
