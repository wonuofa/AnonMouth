"""发布包冒烟验证：真正启动打包后的 AnonMouth.exe，按用户体验跑关键路径。

用法（项目根目录，venv 里跑）：
    .venv\\Scripts\\python.exe tools_verify_release.py
    .venv\\Scripts\\python.exe tools_verify_release.py dist\\AnonMouth.exe

不依赖任何外部素材：临时生成 PNG 立绘/口型、纯音 wav，放到临时目录；
软件设置/日志也都落在临时目录，不污染项目与桌面。
检查：启动与页面、手动导入槽位、中文（pypinyin）/日文（pykakasi）/英文（cmudict）
文本模式、带音频（ffmpeg 解包 + 包络对齐）、预览帧；任何一项失败退出码 1。
"""
from __future__ import annotations

import io
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
DEFAULT_EXE = ROOT / "dist" / "AnonMouth.exe"


def listening_ports() -> dict[int, set[int]]:
    out = subprocess.check_output("netstat -ano", shell=True, text=True, errors="ignore")
    res: dict[int, set[int]] = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) >= 5 and p[0].upper() == "TCP" and p[3].upper() == "LISTENING":
            try:
                port = int(p[1].rsplit(":", 1)[1])
                pid = int(p[4])
            except Exception:
                continue
            res.setdefault(port, set()).add(pid)
    return res


def call(base: str, fn: str, args: dict | None = None):
    req = urllib.request.Request(
        base + "/api/call",
        data=json.dumps({"fn": fn, "args": args or {}}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def make_png(path: Path, color: tuple[int, int, int], w: int = 120, h: int = 140, oval: bool = False):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if oval:
        d.ellipse([10, 10, w - 10, h - 10], fill=color + (255,))
    else:
        d.rectangle([16, 20, w - 16, h - 20], fill=color + (255,))
    im.save(path)


def make_wav(path: Path, seconds: float = 1.2, sr: int = 16000):
    n = int(seconds * sr)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            # 两段发声中间留 0.2s 静音，便于包络对齐也有停顿
            if int(seconds * sr * 0.3) < i < int(seconds * sr * 0.5):
                v = 0
            else:
                v = int(16000 * math.sin(2 * math.pi * 440 * i / sr))
            frames += struct.pack("<h", v)
        w.writeframes(bytes(frames))


def main() -> int:
    exe = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_EXE
    if not exe.is_file():
        print(f"找不到 exe：{exe}")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="anonmouth_verify_"))
    proc = None
    pids: set[int] = set()
    ok = 0
    bad: list[str] = []

    def check(name: str, cond: bool, detail: str = ""):
        nonlocal ok
        if cond:
            ok += 1
            print(f"  [OK]   {name}" + (f" — {detail}" if detail else ""))
        else:
            bad.append(name)
            print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))

    try:
        # 临时素材（只给本次 exe 用）
        assets = tmp / "assets"
        assets.mkdir()
        char = assets / "teto无嘴睁眼.png"
        blink = assets / "teto无嘴闭眼.png"
        make_png(char, (240, 220, 230))
        make_png(blink, (225, 205, 220))
        mouths = {}
        for k, col in zip(("A", "I", "U", "E", "O", "closed"),
                          ((240, 120, 140), (240, 180, 120), (160, 200, 240),
                           (240, 220, 140), (180, 160, 240), (120, 100, 110))):
            p = assets / f"{k}.png"
            make_png(p, col, 48, 36, oval=True)
            mouths[k] = str(p)
        wav = assets / "voice.wav"
        make_wav(wav)

        # 把 exe 单独拷到临时目录再运行（它的设置/上传/日志都落在 exe 所在目录）
        run_dir = tmp / "run"
        run_dir.mkdir()
        exe_run = run_dir / "AnonMouth.exe"
        shutil.copy2(exe, exe_run)

        before = listening_ports()
        proc = subprocess.Popen([str(exe_run), "--no-window"], cwd=str(run_dir))
        base = None
        for _ in range(80):
            time.sleep(0.5)
            now = listening_ports()
            for port, owners in now.items():
                if port in before and before[port] == owners:
                    continue
                try:
                    d = call(f"http://127.0.0.1:{port}", "boot")
                except Exception:
                    continue
                if d.get("ok") and d.get("title") == "AnonMouth":
                    base = f"http://127.0.0.1:{port}"
                    pids |= owners
                    break
            if base:
                break
        check("打包 exe 可启动并响应 boot", bool(base), str(base or ""))
        if not base:
            return 1

        html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8", "ignore")
        check("首页加载（含前端静态资源引用）", "AnonMouth" in html and "clay.css" in html)

        mi = call(base, "manual_info")
        check("手动导入接口 manual_info 正常", bool(mi.get("ok")) and "drafts" in mi)

        r = call(base, "set_manual_slots", {
            "mode": "overlay", "character": str(char), "blink": str(blink), "mouths": mouths})
        check("手动导入槽位保存（贴嘴模式）", bool(r.get("ok")), str(r.get("error") or "")[:80])

        # 文本模式三种语言：分别会用到 pypinyin / pykakasi / cmudict(+其数据文件)
        cases = [
            ("中文文本", "今天天气很好。我们出去走走吧！", ("pypinyin", "中文（pypinyin）")),
            ("日文文本", "君の名前を呼んだ", ("pykakasi", "日文（pykakasi）")),
            ("英文文本", "Never gonna give you up", ("cmudict", "英文（cmudict）")),
        ]
        for label, text, (mod, mod_label) in cases:
            st = call(base, "set_text", {"text": text, "enabled": True})
            m = call(base, "meta")
            check(f"{label}解析/构建可出时间轴（{mod_label}）",
                  bool(st.get("ok")) and bool(m.get("ok")) and len(m.get("notes") or []) > 0,
                  f"error={m.get('error') or ''} notes={len(m.get('notes') or [])}")
            if m.get("ok"):
                dur = float(m.get("duration") or 1.0)
                try:
                    f = urllib.request.urlopen(f"{base}/api/frame?t={min(0.5, dur / 2):.2f}&w=240&q=80", timeout=15).read()
                except Exception as exc:
                    f = b""
                    detail = f"frame err={type(exc).__name__}: {exc}"
                else:
                    detail = f"{len(f)} 字节"
                check(f"{label}模式可出预览帧", len(f) > 1000 and f[:2] == b"\xff\xd8", detail)

        # 带音频 + 文本：走打包的 ffmpeg（解包/包络对齐）
        call(base, "set_spec", {"patch": {"audio": str(wav)}})
        call(base, "set_text", {"text": "Never gonna give you up", "enabled": True})
        m = call(base, "meta")
        check("带音频的文本模式可构建（ffmpeg 解包 + 包络）",
              bool(m.get("ok")) and len(m.get("notes") or []) > 0,
              f"error={m.get('error') or ''}")
        fr = call(base, "manual_info")
        check("手动导入槽位跨操作保留", bool(fr.get("ok"))
              and Path(fr["drafts"]["overlay"]["character"]).name == char.name)

        # 真正跑一次完整导出（MP4 + 音频合成；走打包的 ffmpeg / 渲染线程 / 轮询）
        call(base, "set_adv", {"patch": {"fps": "10", "canvas_w": "240",
                                         "canvas_h": "180", "ask_overwrite": False}})
        call(base, "set_text", {"text": "你好。你好。", "enabled": True})
        st = call(base, "start", {"force": True})
        out = Path(st.get("output") or "")
        deadline = time.time() + 60
        running = bool(st.get("ok"))
        polled = {}
        while running and time.time() < deadline:
            time.sleep(0.4)
            polled = call(base, "poll", {"since": 0})
            running = bool(polled.get("running"))
        if time.time() >= deadline:
            call(base, "cancel")
        size = out.stat().st_size if out.is_file() else 0
        check("完整导出 MP4（含音频）成功",
              bool(st.get("ok")) and not polled.get("error") and size > 1000,
              f"out={out.name} size={size} err={polled.get('error') or st.get('error') or ''}")
        if size > 1000:
            check("导出文件是 MP4 容器", out.read_bytes()[4:8] == b"ftyp",
                  out.read_bytes()[4:12].decode("latin1", "ignore"))

        # 整图切换手动槽位
        call(base, "set_spec", {"patch": {"audio": None}})
        call(base, "set_text", {"text": "你好。", "enabled": True})
        r2 = call(base, "set_manual_slots", {
            "mode": "swap", "character": str(char), "blink": str(blink),
            "mouths": {k: v for k, v in mouths.items() if k != "closed"}})
        m2 = call(base, "meta")
        check("手动导入槽位保存（整图切换）可构建",
              bool(r2.get("ok")) and bool(m2.get("ok")) and m2.get("mode") == "swap"
              and len(m2.get("notes") or []) > 0,
              f"error={r2.get('error') or m2.get('error') or ''}")

        # SRT 字幕：逐字拆音节 + 文本时间轴句表（汉字原文可视化）
        call(base, "set_text", {"text": "", "enabled": False})
        srt = assets / "sub.srt"
        srt.write_text("1\n00:00:00,500 --> 00:00:02,500\n今天天气很好\n\n"
                       "2\n00:00:02,800 --> 00:00:05,200\n我们出去走走吧！\n",
                       encoding="utf-8")
        call(base, "set_spec", {"patch": {"subtitle": str(srt), "midi": None,
                                          "text_mode": False}})
        ms = call(base, "meta")
        phs = ms.get("text_phrases") or []
        nts = ms.get("notes") or []
        check("SRT 字幕可构建为「字幕时间轴」（句表 + 逐字汉字）",
              bool(ms.get("ok")) and ms.get("source") == "subtitle"
              and len(phs) == 2 and phs[0].get("text") == "今天天气很好"
              and "".join(str(n[3]) for n in nts) == "今天天气很好我们出去走走吧"
              and (ms.get("text_info") or {}).get("syllables") == len(nts),
              f"error={ms.get('error') or ''} phrases={len(phs)} notes={len(nts)}")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        bad.append(f"异常：{type(exc).__name__}: {exc}")
    finally:
        try:
            if proc:
                subprocess.run(f"taskkill /PID {proc.pid} /T /F", shell=True, capture_output=True)
            for pid in pids:
                subprocess.run(f"taskkill /PID {pid} /T /F", shell=True, capture_output=True)
        except Exception:
            pass
        time.sleep(0.5)
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if bad:
        print(f"失败 {len(bad)} 项：" + "、".join(bad))
        return 1
    print(f"全部通过（{ok} 项）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
