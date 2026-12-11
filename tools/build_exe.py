"""Build the window into dist/收货助手/收货助手.exe with PyInstaller (a folder, not a single file).

    python tools/build_exe.py

A folder, because the OCR models and opencv are large and a single file would unpack them on every start.
The exe asks Windows for administrator rights itself: the game runs elevated, and without them every
synthetic click is dropped.  data/ and logs/ are created next to the exe on first start.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "收货助手"


def main() -> int:
    # --out NAME builds into dist-NAME/ (a fresh folder: a previous build can stay locked by a running exe or a scanner).
    out = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--out=")), "")
    # --no-admin is only for smoke-testing the package without a UAC prompt; it builds to dist-test/.
    test = "--no-admin" in sys.argv
    out_dir = f"dist-{out}" if out else ("dist-test" if test else "dist")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed"]
    cmd += [] if test else ["--uac-admin"]
    cmd += ["--name", NAME, "--distpath", str(ROOT / out_dir), "--workpath", str(ROOT / "build"),
           "--specpath", str(ROOT / "build"),
           "--paths", str(ROOT),
           "--collect-all", "customtkinter",
           "--collect-all", "rapidocr_onnxruntime",
           "--collect-all", "onnxruntime",
           "--add-data", f"{ROOT / 'mhxy_trade' / 'assets'};mhxy_trade/assets",
           "--hidden-import", "mhxy_trade.gui.launcher", "--hidden-import", "win32api", "--hidden-import", "win32con",
           "--hidden-import", "openpyxl",
           str(ROOT / "tools" / "gui_entry.py")]
    print(" ".join(cmd))
    code = subprocess.call(cmd, cwd=ROOT)
    if code == 0:
        refresh_runtime(ROOT / out_dir / NAME / "_internal")
    return code


# PyInstaller bundles the Visual C++ runtime of the machine's oldest redistributable it finds (here
# msvcp140.dll 14.16 from 2018).  onnxruntime needs a newer one and the packaged exe crashed with an access
# violation inside ``import onnxruntime``; with the runtime of this Windows (14.51) it passes.
RUNTIME_DLLS = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def refresh_runtime(internal: Path) -> None:
    system32 = Path("C:/Windows/System32")
    for name in RUNTIME_DLLS:
        source, target = system32 / name, internal / name
        if source.exists() and target.exists():
            shutil.copy2(source, target)
            print(f"已用系统的 {name} 覆盖包内的旧版本")


if __name__ == "__main__":
    raise SystemExit(main())
