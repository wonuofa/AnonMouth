"""AnonMouth 启动器（双击 AnonMouth.exe，不再用 bat）。

行为：
- 项目目录里有 `.venv` → 用 `pythonw.exe -m desktop.server` 启动（无黑框控制台）；
- 没有 `.venv`、但同目录（或 dist/ 里）有打包好的 `AnonMouth.exe` → 直接启动它；
- 都没有 → 弹出 Windows 对话框说明缺什么，不会静默失败。

启动日志写到 `.logs/launcher.log`；启动失败（缺依赖/导入报错）会弹窗显示日志尾部，
不会只闪一下就没了。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from pathlib import Path

APP_NAME = "AnonMouth"


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def message_box(text: str, title: str = APP_NAME, error: bool = True) -> None:
    """原生消息框（不依赖 tkinter，启动失败时也能看见）。"""
    try:
        flags = 0x10 if error else 0x40      # MB_ICONERROR / MB_ICONINFORMATION
        ctypes.windll.user32.MessageBoxW(None, str(text), str(title), flags)
    except Exception:
        pass


def find_command(base: Path, extra_args: list[str]):
    """返回 (命令, 工作目录, 说明)；找不到返回 None。"""
    for name in ("pythonw.exe", "python.exe"):
        py = base / ".venv" / "Scripts" / name
        if py.is_file():
            return ([str(py), "-m", "desktop.server", *extra_args],
                    str(base), f"源码模式（{name}）")

    # 打包独立版：优先同目录 / dist/ 的 AnonMouth.exe（兼容旧文件名）
    for exe in (base / "AnonMouth.exe", base / "dist" / "AnonMouth.exe",
                base / "自动配口型_粘土版.exe",
                base / "dist" / "自动配口型_粘土版.exe"):
        if not exe.is_file():
            continue
        try:
            same = exe.resolve() == Path(sys.executable).resolve()
        except OSError:
            same = False
        if same:
            continue
        return ([str(exe), *extra_args], str(base), "独立包")
    return None


def main() -> int:
    base = app_dir()
    extra_args = sys.argv[1:]
    found = find_command(base, extra_args)
    if not found:
        message_box(
            "没有找到运行环境，无法启动。\n\n"
            "请任选一种方式：\n"
            "① 在项目目录执行：\n"
            "   python -m venv .venv\n"
            "   .venv\\Scripts\\pip install -r requirements.txt\n"
            "   然后再双击本启动器；\n"
            "② 或者直接双击打包版「dist\\AnonMouth.exe」"
            "（发布包里的 AnonMouth.exe 本身就是独立包）。\n\n"
            f"当前目录：{base}"
        )
        return 1

    cmd, cwd, how = found
    log_dir = base / ".logs"
    log_path = log_dir / "launcher.log"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_f = open(log_path, "wb")
    except OSError:
        log_f = None

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd,
            stdout=log_f or subprocess.DEVNULL,
            stderr=subprocess.STDOUT if log_f else subprocess.DEVNULL,
            creationflags=flags,
        )
    except Exception as exc:
        if log_f:
            log_f.close()
        message_box(f"启动失败：{exc}\n\n目录：{base}")
        return 1

    # 等服务真正起来（最多 20 秒）：看到「[粘土版] / READY」或进程稳定存活即算成功；
    # 如果启动阶段就退出（缺依赖、代码报错），把日志尾部弹窗给用户看。
    t0 = time.time()
    ready = False
    while time.time() - t0 < 20.0:
        if proc.poll() is not None:
            break
        try:
            data = log_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            data = ""
        if "[粘土版]" in data or "READY" in data:
            ready = True
            break
        # 进程还活着、已经过了冷启动时间：说明服务已经进主循环
        if time.time() - t0 > 3.0:
            ready = True
            break
        time.sleep(0.12)

    if log_f:
        try:
            log_f.close()
        except OSError:
            pass

    if not ready and proc.poll() is not None:
        try:
            tail = log_path.read_text(encoding="utf-8", errors="ignore").strip()[-1500:]
        except OSError:
            tail = ""
        message_box(
            "启动失败，后台服务刚启动就退出了。\n\n"
            + (tail or "（没有日志输出）")
            + f"\n\n日志文件：{log_path}"
        )
        return 1

    # 进程已经在后台运行（窗口是 Edge 应用窗口）；启动器本身可以退出了
    return 0


if __name__ == "__main__":
    sys.exit(main())
