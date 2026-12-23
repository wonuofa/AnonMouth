# AnonMouth

**给立绘 / 手书 / 解说用的自动对口型动画工具。**
一张立绘 + 一套口型图 + 乐谱（或字幕 / 台词文本），直接生成逐帧对口型动画；不用建模、不用逐帧 K 嘴。

**最新版本：v3.13（2026-12-23）**
[发布页](https://github.com/wonuofa/AnonMouth/releases) · [在线主页](https://wonuofa.github.io/AnonMouth/) · [素材准备说明](docs/素材准备说明.md)

---

## 下载

- **Windows 10/11 64 位免安装包**（推荐）：
  [AnonMouth_v3.13_win64.zip](https://github.com/wonuofa/AnonMouth/releases/download/v3.13/AnonMouth_v3.13_win64.zip)（约 64 MB）
  解压后双击 **`AnonMouth.exe`**。
  - 设置、拖入的素材、日志都落在 **exe 同目录**（`.lipsync_gui.json` / `.uploads` / `.logs`），请放在可写目录，不要放 `Program Files`。
  - Windows 10/11 自带 Microsoft Edge 时使用无地址栏应用窗口；没有 Edge 会用默认浏览器打开。
- **旧版**：v3.11 及更早（`v2.0` 及以前为 Tk 旧界面）已在 Release 标注「旧版」，功能少很多，请勿下载。
- **旧 Tk 界面源码**：保存在 `legacy-tk` 分支 / 标签 `legacy-tk-v49`，仅作回滚参考，不再维护。

## 它解决什么

| 场景 | AnonMouth 的做法 |
|---|---|
| 术力口 / Vocaloid / SynthV 静态立绘 PV | 直接读 `.svp` / `.vpr` / `.vsqx` / `.ustx` / `.ust` / `.mid` 的音符时间 |
| 手书 / 解说 / 动态漫 | 没有乐谱？粘贴台词文本，或导入 `.srt` / `.vtt` / `.lrc` |
| 不想学 Live2D、不想逐帧 K 嘴 | 只要一张立绘 + 5~6 张口型小图（或每个口型一张整图） |
| 想在 AE / PR / 剪映里做更专业的身体动画 | 导出**只含嘴的动画**（MOV 透明底 / MP4 绿幕底），本工具的动画可逐项关掉 |
| 需要字幕 | 按工程原文导出 **SRT**，可按句或逐音节、可选轨道 |

**不做**：Live2D 建模 / 绑骨 / mesh 变形、视频剪辑（转场/多轨剪辑）、AI 重绘/凭空生成口型、AE 工程导出、批量处理。

---

## 功能一览

### 1. 三种时间来源

| 来源 | 支持格式 | 说明 |
|---|---|---|
| 乐谱 / 工程 | `.svp`、`.vpr`、`.vsqx`、`.ustx`、`.ust`、`.mid` / `.midi` | 多轨工程会弹出选轨；读出力度 / 张力等参数，可在「参数映射」里驱动动画 |
| 字幕 | `.srt`、`.vtt`、`.lrc` | 按句给时间，句内按音节分配 |
| 台词文本 | 直接粘贴文字 | 自动按句末标点断句；中文按字、日文按假名/汉字词级读音、英文按单词、罗马音按音节；有音频时按声音包络（换气/静音）对齐，无音频按节奏估算 |

- 纯音频自动识别（无乐谱/文本）需要 WhisperX，**仅命令行提供**，图形界面不提供。
- 「歌词语言」下拉支持 `auto / zh / ja / en`，会真正应用到解析。

### 2. 素材与口型

- **贴嘴模式（最省素材）**：无嘴立绘 + `a/i/u/e/o/closed` 小嘴图（支持中文命名、序号、`a2/E2` 等同元音变体）。
  - 只有第二套变体（`a2/E2/I2/O2/U2` + `闭嘴`）而没有主口型时，会自动把变体当主口型用。
  - 嘴巴位置可在预览里直接拖动/缩放/旋转/镜像，自动记住。
- **整图切换**：每个口型一张完整立绘（`character_a.png` 或中文 `miku睁眼张嘴a.png`）。
- 逐口型大小、闭眼立绘（眨眼/发力闭眼）、自定义口型、同元音变体轮换（长音/连读换第二张）。

### 3. 时间轴与微调

- **钢琴卷帘**：点音符单独改口型 / 眼睛；滚轮平移、`Ctrl`+滚轮横向缩放、`Alt`+滚轮纵向缩放；高度可拖、可收起。
- **文本时间轴**（台词文本模式）：顶部全曲句条 + 当前句音节带，点音节改口型/眼睛，播放自动跟随当前句。
- **音符级覆盖**（口型 + 眼睛）、撤销 / 重做、播放与音频同步。
- 工程文件 `.wtf` 保存/打开：素材路径、全部参数、覆盖表、嘴巴标定一起带走。

### 4. 动画层（可单独开关）

呼吸缩放、说话弹跳（含挤压/双脚固定）、陀螺转、双关键帧姿态、音频响应、参数映射（响度/力度/张力/气声/口型开合/音高曲线 → 嘴大小/嘴高/弹跳/整体缩放/呼吸/旋转）、随机眨眼、按音高自动闭眼（发力闭眼）。

- 内置效果预设：`唱歌弹跳通用参数（推荐）`、`解说 / 手书（说话感）`、`静态立绘（仅口型）`、`活力弹跳`、`轻柔氛围`；支持用户预设保存/导入/删除。
- 一键画幅：跟随立绘 / 竖屏 1080×1920 / 横屏 1920×1080。

### 5. 导出

| 输出 | 说明 |
|---|---|
| MP4（H.264 + AAC） | 缺背景时压黑底（**MP4 不支持透明通道**） |
| 透明 MOV · RLE（qtrle） | 体积小、编码快，推荐；保留 Alpha |
| 透明 MOV · ProRes 4444 | 高质量、体积大；保留 Alpha，AE/PR 最稳 |
| WebM（VP9）/ GIF | 内置 ffmpeg 下 WebM 透明不可靠，优先选 MOV；GIF 仅预览 |

其它导出能力：

- **只导出嘴（透明底 / 绿幕底）**
  - 只有检测到口型素材（贴嘴模式的小嘴图）时才启用；整图切换或没有口型素材时按钮置灰并说明原因。
  - 面板列出 9 项会烘焙进嘴里的动画（呼吸 / 弹跳 / 陀螺转 / 双关键帧 / 音频响应 / 参数映射 / 同元音变体 / 嘴部微调 / 音符覆盖），可逐项关闭，只影响本次导出。
  - 范围：全画布 / 裁到嘴部（文件名自动带 `宽x高_x_y`）。
  - 格式：**MOV**（透明底，ProRes 4444 / qtrle）或 **MP4**（H.264 无 Alpha，自动导出纯绿幕底 `#00FF00`，剪辑软件里抠绿即可）。
- **导出 SRT 字幕**
  - 文字一律用工程原文（罗马音就原样导出，不翻译、不转假名、不改大小写）。
  - 按句合并 / 逐音节；可调断句停顿阈值、音节间加空格；多轨工程可选导出轨道并实时预览条数与首句样例；不改当前使用的轨道。
- 成片命名自动去素材时间戳前缀并带轨道名；遇到重名会询问或自动加序号，不覆盖旧文件；取消渲染会清理半成品。

---

## 快速开始（3 步）

1. **双击 `AnonMouth.exe`**（发布包内独立版；源码环境用根目录启动器 `AnonMouth.exe`）。
2. 点右上 **「① 选择项目文件夹」** 指向你的素材目录（也可以把图片/工程/音频直接拖进窗口）。
3. 点底部 **「③ 开始生成」**；完成后可「播放成片」或「打开输出文件夹」。

### 素材目录长什么样

**贴嘴模式（推荐）**

```
我的项目/
├─ teto无嘴睁眼.png          无嘴立绘（睁眼）
├─ teto无嘴闭眼.png          可选：闭眼立绘（眨眼用）
├─ 口型/
│  ├─ a.png  i.png  u.png  e.png  o.png
│  └─ closed.png 或 闭嘴.png  （也支持 a2/E2 等第二套变体）
├─ 人声.wav
└─ 人声miku.mid 或 歌.svp     （也可以不用乐谱，改用台词文本）
```

**整图切换**

```
我的项目/
├─ miku睁眼闭嘴.png
├─ miku睁眼张嘴a.png / i / u / e / o
├─ miku闭眼张嘴a.png ...      可选：闭眼版本（眨眼/发力闭眼）
├─ 人声.wav
└─ 歌.svp
```

**没有乐谱？** 左侧素材卡最上面「台词文本」→ **「粘贴台词…」** 粘贴整段台词或歌词（一行一句，或整段直接粘自动断句），有音频更好；保存即启用文本模式。素材卡「效果预设」选「解说 / 手书（说话感）」可一键得到说话风格轻动画。
更细的命名规则、口型素材画法见 [`docs/素材准备说明.md`](docs/素材准备说明.md)。

---

## 在 AE / PR / 剪映里合成嘴部

1. 打开底部 **「只导出嘴…」**（必须在贴嘴模式且已导入口型素材，否则按钮不可用）。
2. 按你的需求决定每一项动画开关：
   - 要在 AE 里自己动身体 → 「全部关闭」或关掉呼吸/弹跳/陀螺转等跟随身体的项，嘴固定位置只做口型；
   - 身体是静止立绘 → 保持开启，位置会直接对齐。
3. 选范围（全画布 / 裁到嘴部）与格式：
   - **MOV（透明底）**：直接叠层，AE / PR 最稳；
   - **MP4（绿幕底）**：H.264 不支持透明，所以铺纯绿 `#00FF00`，在剪辑软件里抠绿使用。
4. 导出后文件名形如 `素材_轨道_嘴_52x46_x398_y708.mov` / `.mp4`，裁切尺寸和左上角坐标已写在名字里。

---

## 从源码运行 / 打包

需要 Windows + Python（已在 3.14 验证；WhisperX 音频识别建议 3.10–3.12）。

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

rem 方式 A：直接启动后端（会打开 Edge 应用窗口）
.venv\Scripts\python.exe -m desktop.server

rem 方式 B：打根目录启动器 AnonMouth.exe（约 8 MB，自动找 .venv，无黑框）
.venv\Scripts\python.exe build_launcher.py

rem 方式 C：打免 Python 独立包 dist\AnonMouth.exe（约 64 MB）
.venv\Scripts\python.exe build_clay_exe.py

rem 回归测试（在临时副本里跑，不动你的设置/素材）
.venv\Scripts\python.exe tools_smoke.py
```

- 打包脚本使用独立临时 workpath/distpath，打包完成后覆盖产物；产物在 `dist/`（已被 git 忽略）。
- 发布包 zip 由 `dist/AnonMouth.exe` + `docs/素材准备说明`（打包时生成的使用说明）+ 发布说明组成。

### 命令行（可选）

```bat
.venv\Scripts\python.exe -m lipsync --config docs\examples\config.example.json --midi song.mid --audio vocal.wav -o out.mp4
```

CLI 支持 `--midi / --audio / --lyrics / -o / --language / --fps / --size / --gpu`，输出格式由 `-o` 扩展名决定（`.mp4` / `.mov` / `.webm` / `.gif` / 目录导出 PNG 帧序列）。纯音频歌词识别可选 `pip install whisperx`。详见 `python -m lipsync --help`。

---

## 仓库结构

```
AnonMouth/
├─ AnonMouth.exe            # 本地源码启动器（由 build_launcher.py 生成，不提交）
├─ build_launcher.py       # 打根目录启动器
├─ build_clay_exe.py       # 打 dist/AnonMouth.exe 独立包
├─ clay_main.py            # 独立包入口
├─ launcher.py             # 启动器逻辑
├─ desktop/                # 桌面端：本地 HTTP 服务 + 粘土风网页 UI
│  ├─ server.py            # 本机服务、静态资源、心跳看门狗
│  ├─ api.py               # 全部后端接口（素材/时间轴/导出/工程/字幕/只导嘴）
│  ├─ schema.py            # 参数面板 schema
│  └─ web/                 # index.html / app.js / clay.css / 图标
├─ lipsync/                # 引擎：解析、G2P、时间轴、渲染、编码
│  ├─ renderer.py          # 逐帧合成 + ffmpeg 编码（含只导嘴、裁切）
│  ├─ timeline.py          # 口型时间轴
│  ├─ project_parser.py    # SVP/VPR/VSQX/UST/USTX 工程解析
│  ├─ srt_parser.py        # SRT/VTT/LRC
│  ├─ text_lyrics.py       # 台词文本 → 音节 + 时间估算/音频包络对齐
│  ├─ g2p.py / romaji.py   # 中/日/英/罗马音 → 音素
│  └─ ...                  # curves / force_blink / overrides / gpu 等
├─ gui.py                  # 共享引擎辅助函数 + 旧 Tk 界面代码（主桌面版不启动它）
├─ tools_smoke.py          # 54 项回归测试
├─ requirements.txt
├─ docs/                   # GitHub Pages 主页 + 用户文档 + 设计稿
│  ├─ index.html / style.css / icon.png
│  ├─ 素材准备说明.md
│  ├─ 功能清单_桌面端.md   # 开发记录与逐版本改动
│  ├─ design/              # 方案_工程文件解析 / 同元音变体 / AE 接入（历史讨论稿）
│  └─ examples/            # config.example.json
└─ README.md
```

## 文档

- [素材准备说明](docs/素材准备说明.md) —— 第一次用先看这个：立绘/口型/乐谱/音频怎么准备
- [功能清单与开发记录](docs/功能清单_桌面端.md) —— 每个版本的改动、根因与验证数据
- 设计稿（历史讨论）：[工程文件解析](docs/design/方案_工程文件解析.md) · [重名检测与同元音变体](docs/design/方案_重名检测与同元音变体.md) · [AE 接入](docs/design/方案_AE接入.md)
- 命令行配置示例：[docs/examples/config.example.json](docs/examples/config.example.json)

## 已知限制

1. **纯音频自动识别不在图形界面里**：无乐谱/字幕时请用「台词文本」模式，或命令行 + WhisperX。
2. **不支持把整个文件夹拖进窗口**（浏览器拿不到文件夹内路径）：请用「① 选择项目文件夹」或逐个选/拖文件。
3. **只导出嘴仅限贴嘴模式**：整图切换时嘴和身体在同一张图里，无法导出独立嘴层。
4. **MP4 不支持透明通道**：要真透明请用透明 MOV；MP4 绿幕底用于抠像。
5. **WebM 透明不可靠**、GPU 渲染仅对 MP4 有效且为实验性（失败自动回退 CPU），透明 MOV 走 CPU。
6. 没有 mesh 变形 / 骨骼 / 转身绑定：只有整体变换 + 口型切换；需要更细腻表演请配合 AE/Live2D 使用（本工具提供嘴部动画素材）。
7. 仓库**不附带任何示例立绘/音频/乐谱**，请使用你有权使用的素材；图标角色为千早爱音（BanG Dream! It's MyGO!!!!!），本工具为非官方同人工具，与官方无关。
