"""打包根目录的专用启动器「AnonMouth.exe」。

用法：
    .venv\\Scripts\\python.exe build_launcher.py
产物：
    AnonMouth.exe（项目根目录，双击即启动；不再需要 bat）
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"


def main() -> int:
    workpath = tempfile.mkdtemp(prefix="lipsync_launcher_build_")
    args = [
        str(VENV_PY), "-m", "PyInstaller",
        "--noconfirm",
        "--workpath", workpath,
        "--onefile", "--windowed",
        "--name", "AnonMouth",
        "--icon", str(ROOT / "desktop" / "web" / "icon.ico"),
        # 启动器本身只用标准库；这些重依赖不打包
        "--exclude-module", "PIL",
        "--exclude-module", "numpy",
        "--exclude-module", "torch",
        "--exclude-module", "tkinter",
        str(ROOT / "launcher.py"),
    ]
    print(" ".join(args), flush=True)
    r = subprocess.run(args, cwd=str(ROOT))
    if r.returncode:
        print("打包失败", r.returncode)
        return r.returncode
    built = ROOT / "dist" / "AnonMouth.exe"
    out = ROOT / "AnonMouth.exe"
    if built.exists():
        built.replace(out)
    if not out.exists():
        print("没找到产物")
        return 1
    print("产物:", out, f"{out.stat().st_size / 1048576:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
