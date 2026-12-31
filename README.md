# EmojiDMRender

全自动直播录制与彩色弹幕渲染工具，支持 B站 / 抖音 / 斗鱼录播，核心亮点是**平台彩色表情包**、**Unicode Emoji表情符号渲染**与 **WebUI 表情图鉴收藏**；下播后自动无损合并分段、生成封面、投稿至 **B站 / AcFun** 并清理源文件。

---

## 一、核心特点

### 1. 平台表情包 & Unicode Emoji表情符号渲染
告别传统字幕里表情变成 `[捂脸]` 纯文字或单色线框的尴尬：直接将平台原生彩色表情与 Unicode Emoji表情符号一同高清渲染进视频。

<p align="center"><img src="assets/crop-emoji.jpg" width="840" alt="传统 ASS 字幕与平台彩色表情渲染效果对比"></p>

### 2. WebUI 表情图鉴收藏与增量更新
内置 `/emojis` 表情图鉴页，可按平台浏览、搜索所有本地与在线同步的官方/房间/隐藏/限时表情，支持只增不删的**增量检查更新**。

<p align="center"><img src="assets/webui-emoji-douyin.jpg" width="560" alt="WebUI 抖音表情图鉴"></p>

### 3. 礼物 / SC / 上舰圆角面板
支持左右自由配置（默认左侧 SuperChat、右侧礼物与上舰），按金额自动匹配配色与停留时长，并支持同人连续送礼合并累加（如 `送出 跑车 ×3`）。

<p align="center"><img src="assets/crop-panel.jpg" width="520" alt="左侧 SuperChat 与右侧礼物/上舰累加面板"></p>

### 4. VIP 胶囊高亮
按 UID 或昵称配置 `vip_users`，自动附加 `用户名:内容` 前缀与自定义颜色的高亮椭圆胶囊边框。

<p align="center"><img src="assets/crop-vip.jpg" width="560" alt="VIP 胶囊高亮效果"></p>

### 5. 自动字体回退，告别豆腐块 `□`
当主字体缺少生僻字或楔形文字等冷门字符时，自动从系统已安装字体中回退补全字形，避免出现方框缺字。

<p align="center"><img src="assets/crop-cuneiform.jpg" width="560" alt="楔形文字等生僻字符自动回退渲染"></p>

### 6. 全流程自动化与 WebUI 后台
- **自动后处理**：自动统一 1080p 画面与音频规格，下播后直接无损合片（支持横竖屏切换兜底）；支持智能人脸抽帧或模板叠加封面、B站周期追加分 P 与自动进合集、定时移入回收站。

  <p align="center"><img src="assets/cover-modes.jpg" width="840" alt="三种自动封面模式：抽帧、模板渲染、渲染在抽帧之上"></p>

- **WebUI 管理（默认 `http://127.0.0.1:5000`）**：任务启停与配置差异热生效、内置**投稿速查**（实时查询 B站分区 `tid` / 合集 `season_id` / 一键同步合集标题 / 常用占位符）、多平台账号扫码与续期、实时彩色日志流，以及三套可切换暗色主题。

---

## 二、渲染与转码引擎对比与选型

`render_args.engine` 支持填写单个引擎，也支持列表写法（如 `engine: [transcode, gpu_render]`）在同一主播任务下并行产出纯净版与弹幕版：

| 引擎 | 平台彩色表情 | Unicode Emoji表情符号 | VIP 胶囊 / 圆角面板 | 硬件要求 | 渲染速度 | 适用场景 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`gpu_render`**<br>（默认推荐） | ✅ | ✅ | ✅ | 需 NVIDIA 显卡 | 快（8.1x） | 有 N 卡，弹幕版首选 |
| **`cpu_render`** | ✅ | ✅ | ✅ | 仅需 CPU | 较慢（4.3x） | 无 N 卡，但需要彩色表情 |
| **`ass_render`** | ❌ 退化为 `[文本]` | ❌ 退化为单色线框 | ✅ 矢量框 | 仅需 CPU | 快（8.3x） | 无 N 卡，仅需普通文字弹幕 |
| **`transcode`** | 纯净无弹幕 | 纯净无弹幕 | 纯净无弹幕 | GPU / CPU | 极快 | 仅需纯净版，或与弹幕引擎组合双出 |

> - 渲染速度为 1080p60 1 小时录像实测参考（RTX 4070 Ti SUPER），实际速度视本机 CPU 与显卡而定。
> - 默认统一重编码为标准 1080p 规格，避免直播中途分辨率或参数变化导致合片拆段；若仅需无弹幕纯净版且追求零重编码，可将 `engine` 设为 `transcode` 并把 `video_codec` / `audio_mode` 设为 `copy`。

以下为同一视频、同一份弹幕在相同时间点的原始纯净画面与三大引擎渲染效果对比：

<p align="center"><img src="assets/engine-compare.jpg" alt="原始画面与三大渲染引擎同帧对比"></p>

---

### 竖屏公屏（可选）

在现有的 `render_args.danmaku` 下把 `layout` 改成 `chat`，就能在画面下方按“昵称：消息”显示弹幕。默认仍是 `r2l`，不会根据视频方向自动切换。

```yaml
render_args:
  danmaku:
    layout: chat
    fontsize: 36
    vertical_ratio: 0.3
    chat_duration: 6
    margin_bottom: 60px
    margin_x: 16px
```

新消息每 160 毫秒合批上推，旧消息在公屏顶部逐渐淡出，安静时最多保留 `chat_duration` 秒。公屏为开启的卡片预留相应侧的宽度，即使暂时没有礼物也不会左右跳动。想贴近左侧，可以关闭左侧卡片或把它们放在右侧。长消息按单行宽度截短并显示省略号，密集时优先显示最近的消息，原始事件文件不变。

## 三、安装与使用

### 1. 环境要求与安装

- **系统**：Windows x64
- **Python**：**3.12**（请直接使用 3.12）
- **运行环境（FFmpeg / GPU / 浏览器）**：程序启动时会自动检测 `tools/` 与系统 `PATH` 中的 FFmpeg、显卡及浏览器环境；若有缺失，可在 WebUI 右上角「**`⋮` → 环境**」中**一键安装**（FFmpeg 也可手动放入 `tools/` 目录或加入系统 `PATH`）。各平台账号直接在 WebUI 内扫码登录，无需额外安装 `biliup.exe`。
- **显卡（推荐）**：`requirements.txt` 仅含基础依赖（不含 GPU 渲染组件）。默认配置启用 `gpu_render`，有 NVIDIA 显卡（驱动版本 ≥ 528）建议在 WebUI「**`⋮` → 环境**」一键安装 GPU 依赖或执行下方第 3 步；未安装时会自动回退到 CPU 渲染（无 N 卡建议在 `configs/global.yml` 中改为 `engine: cpu_render` 与 `use_gpu_encode: false`）。

```powershell
# 1. 下载代码并进入项目目录（或从 Releases 下载解压后进入目录）
git clone https://github.com/zhixin626/EmojiDMRender.git
cd EmojiDMRender

# 2. 创建虚拟环境并安装基础依赖
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. （有 NVIDIA 显卡推荐）安装 GPU 渲染依赖，也可启动后在 WebUI「⋮ → 环境」一键安装
.\venv\Scripts\python.exe -m pip install -r requirements-gpu.txt
```

### 2. 快速开始

配置按 **`DMR/Config/default.yml` → `configs/global.yml` → `configs/<主播名>.yml`** 三层顺序覆盖。首次运行 `main.py` 会自动从 [configs_example/](configs_example/) 初始化 `configs/` 目录，完整参数与注释见 [default.yml](DMR/Config/default.yml)。

在 `configs/` 下新建 `<主播名>.yml`，填入直播间地址与输出目录即可：

```yaml
enable: true

common_event_args:
  auto_upload: true  # 暂不需要自动投稿可改为 false

merge_args:
  merge_type: [dm_video]

download_args:
  url: https://live.bilibili.com/123456
  output_dir: Tasks文件/示例主播

upload_args:
  dm_video:
    platform: bilibili
    account: b站_主账号
    tid: 65
    title: '[{STREAMER.NAME}] {STIME.MONTH}月{STIME.DAY}日直播回放'
    tag: 直播回放
```

启动程序：

```powershell
.\venv\Scripts\python.exe main.py
```

启动程序后会自动打开 `http://127.0.0.1:5000`，首次使用建议到「表情」页，分别切到 **B站 / 抖音 / 斗鱼** 点击**检查更新**下载各平台表情包。

### 3. 开播手机提醒（Bark，可选）

使用免费的 iOS / iPadOS **Bark** App，主播开播时手机自动收到带头像与标题的弹窗通知，点击直接跳转对应直播 App。

<p align="center"><img src="assets/bark-notify.jpg" width="380" alt="Bark 开播推送通知效果"></p>

1. App Store 安装 **Bark**，复制首页示例链接中的 `<你的Key>`。
2. 在项目根目录运行命令写入 `.login_info/.env`：
   ```powershell
   New-Item -ItemType Directory -Force .login_info | Out-Null; Set-Content -Encoding UTF8 .login_info\.env "BARK_KEY=你的Key"
   ```
3. 在 `configs/global.yml` 或单个 `<主播名>.yml` 中开启并重启程序生效：
   ```yaml
   bark_args:
     is_bark: true
     sound: birdsong  # 可选：birdsong / glass / healthnotification / silence
   ```

---

## 四、项目介绍

### 独立命令行脚本
除主程序 `main.py` 外，各核心环节也支持单独离线调用：
- `render_only.py`：批量离线渲染文件夹内的录像与 `.jsonl`/`.ass`（支持 `--minutes 3` 快速预览、`--transcode` 纯净转码）。
- `merge_only.py`：单独执行分段无损合并。
- `upload_only.py`：按任务配置单独并行分 P 投稿。
- `cover_only.py`：交互式生成视频抽帧或模板封面。

<details>
<summary>目录结构概览（点击展开）</summary>

```text
DMR/
├── Config/              # 三层配置解析、变更对比与回滚
├── Task/                # 录播 → 渲染 → 合并 → 上传 → 清理全流程调度
├── Downloader/          # 直播视频流与弹幕录制
├── Render/              # 弹幕渲染（GPU / CPU / ASS）与纯净转码
├── Merger/              # 同规格分段无损合并与超长切分
├── Uploader/            # B站与 AcFun 自动投稿
├── Cleaner/             # 延迟移动、删除与移入回收站
├── Cover/               # 封面智能抽帧与模板生成
├── LiveAPI/             # B站 / 抖音 / 斗鱼直播间状态与弹幕接入
├── Login/               # Cookie 管理、多平台扫码登录与凭证续期
├── EmojiPack/           # 三平台表情包增量同步
└── WebService/          # WebUI 管理后台
```

</details>

---

## 致谢

本项目初始基于 [SmallPeaches/DanmakuRender](https://github.com/SmallPeaches/DanmakuRender) 进行深度重构与重写，并参考和使用了以下开源项目：
[THMonster/danmaku](https://github.com/THMonster/danmaku)、[wbt5/real-url](https://github.com/wbt5/real-url)、[ForgQi/biliup](https://github.com/ForgQi/biliup)。

**本程序仅供研究学习使用！**
