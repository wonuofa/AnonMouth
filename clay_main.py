"""粘土版入口（打包成 exe 用）。

双击 exe = 起本地服务 + 打开 Edge 应用窗口；带 --no-window 只起服务（自测用）。
"""
import sys
from pathlib import Path

# 源码运行时保证能 import desktop / lipsync
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop.server import main  # noqa: E402

if __name__ == "__main__":
    main()
