"""Build script to package 'NIKKE T10 装备计算器.exe' (standalone Windows executable)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ICO = ROOT / "assets" / "app_icon.ico"
EXE_NAME = "NIKKE T10 装备计算器"

cmd = [
    sys.executable,
    "-m",
    "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--windowed",
    "--name",
    EXE_NAME,
    "--icon",
    str(ICO),
    "--add-data",
    f"{ROOT / 'ui'};ui",
    "--add-data",
    f"{ICO};assets",
    "--collect-all",
    "webview",
    "--collect-all",
    "clr_loader",
    "--collect-all",
    "pythonnet",
    str(ROOT / "app.py"),
]

print("Running:", " ".join(cmd))
subprocess.run(cmd, cwd=str(ROOT), check=True)
exe_path = ROOT / "dist" / f"{EXE_NAME}.exe"
print(f"\nBuild complete! Executable: {exe_path} ({exe_path.stat().st_size / (1024*1024):.1f} MB)")
