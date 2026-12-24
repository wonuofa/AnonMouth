"""打包 AnonMouth 为单文件 exe（桌面端当前形态：Python 引擎 + Edge 应用窗口）。

用法：
    .venv\\Scripts\\python.exe build_clay_exe.py            # 无控制台（给用户）
    .venv\\Scripts\\python.exe build_clay_exe.py --console  # 带控制台（自测用，能看到报错）

产物：dist/AnonMouth.exe
注意：设置/上传素材/日志都落在 **exe 所在目录**（desktop/api.py 的 _app_dir），
      所以 exe 要放在一个可写的文件夹里（别放 Program Files）。
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"


def main() -> int:
    console = "--console" in sys.argv

    import imageio_ffmpeg
    ff = Path(imageio_ffmpeg.get_ffmpeg_exe())

    workpath = tempfile.mkdtemp(prefix="lipsync_clay_build_")
    distpath = tempfile.mkdtemp(prefix="lipsync_clay_dist_")
    args = [
        str(VENV_PY), "-m", "PyInstaller",
        "--noconfirm",
        "--workpath", workpath,
        "--distpath", distpath,
        "--onefile",
        "--console" if console else "--windowed",
        "--name", "AnonMouth",
        "--icon", str(ROOT / "desktop" / "web" / "icon.ico"),
        # 前端静态文件：server.py 用 Path(__file__).parent/"web" 找它们
        "--add-data", f"{ROOT / 'desktop' / 'web'};desktop/web",
        "--add-data", f"{ROOT / 'README.md'};.",
        # ffmpeg（透明 MOV / 合成音频都靠它）
        "--add-binary", f"{ff};imageio_ffmpeg/binaries",
        # 读音词典与数据：缺任何一项，打包版都会在「中文 / 日文 / 英文」文本解析时报缺依赖
        # cmudict 导入时会读 importlib.metadata 版本并加载 data/cmudict.dict →
        # 必须同时带模块、data 和 dist-info（--collect-all 一次给全）；
        # 以前只漏了它，界面报「解析英文需要 cmudict，请先 pip install cmudict」。
        "--collect-all", "cmudict",
        "--collect-data", "pypinyin",
        "--collect-data", "pykakasi",
        "--collect-submodules", "mido",
        "--collect-all", "sounddevice",
        # GPU 渲染（MP4）：moderngl + glcontext（wgl/mgl 编译扩展）；
        # 之前误排除，导致发布版勾选 GPU 永远走回退 CPU
        "--collect-all", "moderngl",
        "--collect-all", "glcontext",
        "--hidden-import", "yaml",
        "--hidden-import", "mido",
        "--collect-submodules", "lipsync",
        "--hidden-import", "desktop.api",
        "--hidden-import", "desktop.schema",
        # 这些在 exe 里一律不用
        "--exclude-module", "torch",
        "--exclude-module", "whisperx",
        "--exclude-module", "pywebview",
        str(ROOT / "clay_main.py"),
    ]
    print(" ".join(args), flush=True)
    r = subprocess.run(args, cwd=str(ROOT))
    if r.returncode:
        print("打包失败", r.returncode)
        return r.returncode
    built = Path(distpath) / "AnonMouth.exe"
    out = ROOT / "dist" / "AnonMouth.exe"
    if built.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        built.replace(out)
    print("产物:", out, f"{out.stat().st_size / 1048576:.1f} MB" if out.exists() else "（没找到）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
