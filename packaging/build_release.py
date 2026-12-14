"""Build GRDX for release on this OS (Mac or Windows), test it, and zip it.

    python packaging/build_release.py            # → dist/GRDX-mac.zip or dist/GRDX-windows.zip

Same PyInstaller flags as build_app.sh, but no home.txt (an installed copy keeps projects in
~/Documents/GRDX) and nothing is installed. Used by .github/workflows/release.yml.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PK = ROOT / "packaging"
DIST, WORK = ROOT / "dist", ROOT / "build" / "release"
WIN, MAC = sys.platform == "win32", sys.platform == "darwin"


def icon() -> Path:
    if MAC:
        return PK / "icon.icns"
    from PIL import Image                        # Windows: .ico from the committed icon.png
    ico = WORK / "icon.ico"
    ico.parent.mkdir(parents=True, exist_ok=True)
    Image.open(PK / "icon.png").save(ico, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    return ico


def build():
    if (PK / "home.txt").exists():
        print("note: packaging/home.txt is left out of the release build")
    sep = os.pathsep
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--log-level", "WARN",
            "--name", "GRDX", "--icon", str(icon()),
            "--add-data", f"{ROOT / 'ui'}{sep}ui",
            "--collect-submodules", "grdx", "--collect-all", "highspy", "--collect-all", "shapely",
            "--collect-submodules", "numba", "--hidden-import", "olefile",
            "--add-data", f"{ROOT / 'grdx'}{sep}grdx",
            "--python-option", "X utf8",               # read/write files as UTF-8 on Windows too
            "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK)]
    if MAC:
        args += ["--osx-bundle-identifier", "com.drewpfitzner.grdx"]
    subprocess.run(args + [str(ROOT / "app.py")], check=True, cwd=ROOT)


def exe() -> Path:
    return DIST / ("GRDX.app/Contents/MacOS/GRDX" if MAC else "GRDX/GRDX.exe" if WIN else "GRDX/GRDX")


def selftest():
    """Run the built app's selftest in an empty home (no survey data); a windowed .exe has no console,
    so it writes to a log file."""
    home, log = WORK / "home", WORK / "selftest.txt"
    shutil.rmtree(home, ignore_errors=True)
    env = {**os.environ, "GRDX_HOME": str(home)}
    env.pop("GRDX_SURVEY", None)
    r = subprocess.run([str(exe()), "selftest", str(log)], env=env, timeout=900)
    print(log.read_text(encoding="utf-8") if log.exists() else "(no selftest log)")
    if r.returncode != 0:
        sys.exit(f"selftest failed (exit {r.returncode})")


def zip_it() -> Path:
    if MAC:
        z = DIST / "GRDX-mac.zip"
        z.unlink(missing_ok=True)
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(DIST / "GRDX.app"), str(z)], check=True)
    else:
        z = DIST / f"GRDX-{'windows' if WIN else 'linux'}.zip"
        z.unlink(missing_ok=True)
        shutil.make_archive(str(z.with_suffix("")), "zip", DIST, "GRDX")
    print(f"{z} {z.stat().st_size / 1e6:.0f} MB")
    return z


if __name__ == "__main__":
    build()
    if "--no-test" not in sys.argv:
        selftest()
    zip_it()
