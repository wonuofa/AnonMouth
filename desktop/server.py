"""桌面版入口：本机 HTTP 服务 + 浏览器壳（Edge --app 或 pywebview）。

零新依赖：只用标准库 http.server + tkinter 的文件对话框。
用法：python -m desktop.server  （或双击 启动器_粘土版.bat）
"""

from __future__ import annotations

import json
import mimetypes
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent   # 代码根（含 lipsync/），冻结时是 _MEIPASS
WEB = Path(__file__).resolve().parent / "web"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop import api  # noqa: E402


# ------------------------------------------------------------------ 对话框桥

class DialogBridge:
    """HTTP 线程里发请求，主线程（Tk）弹出真正的系统对话框。"""

    def __init__(self):
        self.q: "queue.Queue" = queue.Queue()
        self.parent = None      # Tk 根窗口：对话框要挂它，否则会被 Edge 窗口压在后面
        self.busy = False       # 同一时间只允许一个对话框，避免点两下排队卡死

    def ask(self, fn):
        ev = threading.Event()
        box: dict = {}
        self.q.put((fn, box, ev))
        if not ev.wait(timeout=900):
            return ""
        return box.get("v") or ""

    def pump(self, root):
        while True:
            try:
                fn, box, ev = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                root.update_idletasks()
                # 把对话框提到最前：Edge 的 --app 窗口经常把 Tk 对话框盖住，
                # 用户看到的就是「点了没反应」
                root.attributes("-topmost", True)
                root.lift()
                root.focus_force()
                root.update()
                box["v"] = fn()
            except Exception:
                box["v"] = ""
            finally:
                try:
                    root.attributes("-topmost", False)
                except Exception:
                    pass
                ev.set()
        try:
            root.after(60, lambda: self.pump(root))
        except Exception:
            pass        # 根窗口已销毁就别再排了，不然整条队列会永久停摆


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "LipSyncClay/1.0"

    def log_message(self, fmt, *args):   # 安静：不往控制台刷请求日志
        return

    # ---------- 静态文件 ----------
    def _send_file(self, path: Path, cache: bool = True):
        if not path.is_file():
            self.send_error(404, "not found")
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8"
                                                  if ctype.startswith("text")
                                                  or "javascript" in ctype
                                                  or "json" in ctype else ""))
        self.send_header("Content-Length", str(len(data)))
        if cache:
            self.send_header("Cache-Control", "public, max-age=3600")
        else:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code: int = 200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ---------- 路由 ----------
    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        try:
            if path in ("/", "/index.html"):
                self._send_file(WEB / "index.html", cache=False)
            elif path in ("/favicon.ico", "/favicon.png", "/icon.png"):
                self._send_file(WEB / ("icon.ico" if path.endswith(".ico") else "icon.png"),
                                cache=True)
            elif path.startswith("/static/"):
                rel = path[len("/static/"):].replace("\\", "/")
                target = (WEB / rel).resolve()
                if not str(target).startswith(str(WEB.resolve())):
                    self.send_error(403)
                    return
                self._send_file(target, cache=False)
            elif path == "/api/frame":
                self._frame(parse_qs(url.query))
            elif path == "/api/audio":
                self._audio()
            elif path == "/api/ping":
                api.PING["last"] = time.time()
                self._json({"ok": True})
            else:
                self.send_error(404)
        except BrokenPipeError:
            pass
        except Exception as exc:
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self):
        url = urlparse(self.path)
        try:
            if url.path == "/api/upload":
                self._upload(url)
                return
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
            if url.path == "/api/call":
                api.PING["last"] = time.time()
                fn = body.get("fn") or ""
                args = body.get("args") or {}
                self._json(api.call(fn, args))
            elif url.path == "/api/quit":
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.send_error(404)
        except BrokenPipeError:
            pass
        except Exception as exc:
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)

    def _upload(self, url):
        """拖拽/粘贴进来的文件：二进制流直接落盘，几百 MB 的 wav 也不会炸内存。"""
        import base64
        import time as _t
        qs = parse_qs(url.query)
        raw = (qs.get("name") or ["file"])[0]
        hdr = self.headers.get("X-Filename")
        if hdr:
            try:
                raw = base64.urlsafe_b64decode(hdr + "===").decode("utf-8")
            except Exception:
                pass
        name = Path(str(raw)).name or "file"
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._json({"ok": False, "error": "空文件"}, 400)
            return
        api.UPLOADS.mkdir(exist_ok=True)
        target = api.UPLOADS / f"{int(_t.time() * 1000)}_{name}"
        got = 0
        try:
            with open(target, "wb") as fh:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
                    remaining -= len(chunk)
        except Exception as exc:
            try:
                target.unlink()
            except OSError:
                pass
            self._json({"ok": False, "error": f"写盘失败：{exc}"}, 500)
            return
        if got != length:
            try:
                target.unlink()
            except OSError:
                pass
            self._json({"ok": False, "error": f"只收到 {got}/{length} 字节"}, 400)
            return
        self._json({"ok": True, "path": str(target), "size": got,
                    "ext": target.suffix.lower()})

    def _audio(self):
        """给前端 <audio> 用：支持 Range，播放器才能拖动进度。"""
        import os as _os
        src = (api.STATE.get("spec") or {}).get("audio")
        if not src or not Path(src).exists():
            self.send_error(404, "no audio")
            return
        size = _os.path.getsize(src)
        ctype = mimetypes.guess_type(src)[0] or "audio/wav"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        code = 200
        if rng and rng.startswith("bytes="):
            part = rng[6:].split("-")
            try:
                if part[0]:
                    start = int(part[0])
                if len(part) > 1 and part[1]:
                    end = int(part[1])
            except ValueError:
                start, end = 0, size - 1
            code = 206
        length = max(0, end - start + 1)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(src, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _frame(self, qs):
        try:
            t = float((qs.get("t") or ["0"])[0])
            w = int((qs.get("w") or ["900"])[0])
            q = int((qs.get("q") or ["82"])[0])
        except ValueError:
            t, w, q = 0.0, 900, 82
        data = api.frame(t, max(240, min(1600, w)), max(50, min(95, q)))
        if not data:
            self.send_error(503, "preview not ready")
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


# ------------------------------------------------------------------ 启动

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _edge_path() -> str | None:
    cands = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in cands:
        if Path(c).exists():
            return c
    return None


def _open_window(url: str):
    """优先 Edge 应用模式（无地址栏，像原生窗口），否则退回默认浏览器。"""
    exe = _edge_path()
    if exe:
        profile = Path(os.environ.get("TEMP", ".")) / "lipsync_clay_profile"
        subprocess.Popen([exe, f"--app={url}", "--window-size=1500,960",
                          f"--user-data-dir={profile}",
                          "--disable-features=Translate",
                          "--no-first-run", "--no-default-browser-check"])
        return "edge"
    import webbrowser
    webbrowser.open(url)
    return "browser"


def _watchdog_should_exit(last: float, running: bool,
                          idle_limit: float = 150.0, now: float | None = None) -> bool:
    """没心跳太久、且没在渲染 → 才允许退出。"""
    if not last:
        return False
    now = time.time() if now is None else now
    return (now - last) > idle_limit and not running


def _install_crash_log() -> None:
    """未捕获异常写到 .logs/last_crash.txt（关掉控制台后没地方看报错）。"""
    import traceback
    try:
        base = Path(api.ROOT) / ".logs"
    except Exception:
        base = Path.cwd() / ".logs"

    def dump(kind: str, et, ev, tb) -> None:
        try:
            base.mkdir(parents=True, exist_ok=True)
            with open(base / "last_crash.txt", "a", encoding="utf-8") as fh:
                fh.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {kind} ===\n")
                fh.write("".join(traceback.format_exception(et, ev, tb)))
        except Exception:
            pass
        try:
            sys.__excepthook__(et, ev, tb)
        except Exception:
            pass

    sys.excepthook = lambda et, ev, tb: dump("main", et, ev, tb)

    def thook(args) -> None:
        name = args.thread.name if args.thread else "?"
        dump("thread:" + name, args.exc_type, args.exc_value, args.exc_traceback)

    threading.excepthook = thook


def main():
    api.PING = {"last": 0.0, "started": time.time()}
    try:
        _install_crash_log()
    except Exception:
        pass
    api.load_settings()

    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    bridge = DialogBridge()
    bridge.parent = root
    api.DIALOG = bridge
    bridge.pump(root)

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    url = f"http://127.0.0.1:{port}/"
    if "--no-window" in sys.argv:
        how = "headless"
        print(f"[粘土版] {url}  (headless)", flush=True)
        print("READY", url, flush=True)
        while True:
            time.sleep(3600)
    how = _open_window(url)
    print(f"[粘土版] {url}  ({how})", flush=True)

    # 前端每 2 秒 ping；窗口关掉后没心跳就退出，避免留下孤儿进程。
    # 注意：窗口在后台时浏览器会把定时器降频到一分钟一次，所以
    # ① 超时放宽到 150 秒 ② 正在渲染/导出时绝不退出（否则渲染中途进程被杀，
    # 界面就"卡住"了，半成品留在磁盘上）。
    def watchdog():
        while True:
            time.sleep(5)
            last = api.PING["last"]
            if not last:
                continue
            try:
                running = bool(api.JOB.get("running"))
            except Exception:
                running = False
            if _watchdog_should_exit(last, running):
                print(f"[粘土版] 前端 {int(time.time() - last)} 秒没有心跳，退出", flush=True)
                httpd.shutdown()
                os._exit(0)

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
