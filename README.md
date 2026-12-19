<div align="center">

![WorkBuddy Skydive Hero Banner](docs/assets/hero-banner.jpg)

# 🪂 WorkBuddy Skydive

### **别花 $200/月 眼馋 OpenAI Skydive 了！**
**给 WorkBuddy 装上这个免费开源插件，直接解锁「实时语音指挥 + 透明画框标注 + Windows 跨应用控屏 + 毫秒级急停接管」全套体感！**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=for-the-badge&logo=windows11&logoColor=white)](https://github.com/doubletooyang/WorkBuddy-Skydive)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/Protocol-MCP%202.x%20stdio-38BDF8?style=for-the-badge)](https://modelcontextprotocol.io/)
[![ASR](https://img.shields.io/badge/Voice-100%25%20Offline%20SenseVoice-34D399?style=for-the-badge)](https://github.com/k2-fsa/sherpa-onnx)
[![Cost](https://img.shields.io/badge/Extra%20LLM%20API-%240%20Free-F59E0B?style=for-the-badge)](#为什么做这个项目)
[![License](https://img.shields.io/badge/License-MIT-A855F7?style=for-the-badge)](LICENSE)

**动动嘴让 AI 看屏干活 · 随时语音插话改需求 · 不放心就切「教学模式」只画框教你点 · 喊一声「停」或双击 `Esc` 立刻交权**

[⚡ 30 秒极速体验](#-30-秒极速上手无需装-workbuddy-也能先玩) · [🔌 接入 WorkBuddy](#-正式挂载到-workbuddy--codebuddy) · [🧠 核心架构](#-系统架构一目了然) · [🛡️ 安全护栏](#-安全与防误触设计) · [🛠️ MCP 工具表](#-暴露给-workbuddy-的-mcp-工具)

</div>

---

## 🔥 为什么做这个项目？

最近 OpenAI 发布的 **Skydive** 彻底火出圈了——**一边说话，一边看 AI 在你屏幕上画框指路、自己动鼠标跨软件干活，随时可以插话打断**，这才是桌面 AI Agent 该有的交互形态。

但现实是：官方 Skydive 绑定高价订阅与封闭生态。很多人其实并不是非要卷到视频流级别的大模型，而是**想在自己的 WorkBuddy 里，用零额外成本跑通这套「语音 + Computer Use + 透明视觉引导 + 随时接管」的丝滑流程**。

于是就有了 **`WorkBuddy Skydive`** —— 一个严格遵循 WorkBuddy / CodeBuddy 官方插件规范（`.codebuddy-plugin/plugin.json` + `.mcp.json` + `skills/` + `commands/` + `hooks/`）打造的**开源平替插件**！

---

## ⚔️ OpenAI Skydive vs WorkBuddy Skydive

> 我们不吹牛、实事求是：底层视频流速度官方肯定遥遥领先，但在**零额外 API 费、离线隐私、教学/代操双模式与开源可扩展性**上，这个插件拉满了实用体验！

| 维度 | OpenAI Skydive | 🪂 WorkBuddy Skydive（本项目） |
| --- | --- | --- |
| **使用成本** | 需高阶 Pro / Business 订阅 | **100% 开源免费**，复用 WorkBuddy 原生大脑，**零额外模型 API 费** |
| **语音识别隐私** | 云端语音流 | **100% 本地 CPU 离线**（Silero VAD + SenseVoice Int8），无独显也能跑 |
| **屏幕视觉引导** | 桌面叠加框/箭头 | **PySide6 全屏透明点击穿透画板 + 顶部灵动岛控制条** |
| **截屏防自遮挡** | 原生实现 | **Win32 `WDA_EXCLUDEFROMCAPTURE` 黑科技**：人眼看得见画框，AI 截屏完全隐身 |
| **控件精准定位** | 端到端视觉模型 | **截屏 + Windows UIA Set-of-Mark (SoM) 数字编号**，普通视觉模型也能指哪打哪 |
| **双模式切换** | 演示 / 自动操作 | **一键/语音秒切「🤖 代操 Act」与「👆 教学 Guide（只画绿框绝不动鼠标）」** |
| **高危安全门禁** | 内置确认 | **支付 / 删除 / 发消息 / 危险终端命令 / `Alt+F4` 自动弹窗 + 语音说「确认/取消」** |
| **急停接管** | 动鼠标 / 双击 Esc / 语音 | **三重毫秒急停**：语音喊「停」 + 双击 `Esc` + 物理鼠标大幅移动立刻让权 |
| **独立试玩** | 绑定客户端 | **自带一键独立演练模式**，还没装 WorkBuddy 也能立刻体验完整体感 |

---

## ✨ 5 大硬核体感黑科技

### 1. 🎙 开口即控：CPU 也能秒级响应的 100% 离线中英语音
- 基于 `sherpa-onnx` 集成 **Silero VAD + SenseVoice Int8**，专为中英文混合桌面场景优化（说「打开 Chrome」「按 Ctrl+S」「点右上角导出」精准识别）。
- 支持 **自动监听（VAD）/ 按住说话（PTT / 全局 `F8`）/ 静音** 三态一键切换，外加胶囊内嵌 **💬 文字输入框** 兜底。
- 内置 Windows SAPI5 本地离线语音播报（TTS），**播报期间自动静音麦克风 VAD**，彻底杜绝 AI 自己听自己说话的回声死循环。

### 2. 🪄 顶部灵动岛控制条 +「截屏隐身」透明画板
- **Top Capsule（可自由拖动）**：实时滚动当前执行步骤、5 格动态麦克风电平条、模式切换、收音切换、文字插话框、高危确认抽屉与红色急停按钮。
- **Annotation Canvas（全屏透明点击穿透）**：带呼吸脉冲动画的发光选框、动态指向箭头与步骤说明气泡，**原生支持 Windows 125% / 150% / 200% 高 DPI 物理坐标精准对齐**。
- **独家小细节**：启用 Windows `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`，悬浮条与红框**只对你的眼睛可见，对 `mss` 截屏完全隐形**，AI 永远不会被自己画的框遮挡视线！

### 3. 🤖 ⇄ 👆 「代操模式」与「教学模式」语音秒切
- **代操模式（Act）**：先画蓝色发光框预告 450ms → 光标缓动滑向目标 → 执行点击/中文输入/快捷键 → 再看屏验证结果。
- **教学模式（Guide）**：随时说一句 **「切换教学模式」** 或 **「只画框别帮我点」**，插件立刻锁死键鼠输出，只在屏幕上画**绿色高亮框 + 动态箭头 + 语音提示**，手把手教你点！

### 4. 🛑 中途语音插话 + 三重毫秒级急停让权
- **不跟人抢鼠标**：AI 干活时，一旦检测到 **语音喊「停/别动/暂停」**、**任意时刻双击 `Esc`** 或 **大幅晃动物理鼠标**，毫秒级中断当前动作，清空画框，交还控制权。
- **随时插话改方向**：AI 干活间隙你直接开口说新要求，离线 ASR 会即时将指令写入高优先级队列，在下一个工具节点立刻塞回 WorkBuddy 调整路线。

### 5. 🛡️ 高危操作自动拦截确认（可动嘴审批）
- 命中 **支付/下单、删除/清空、发消息/发布（含通讯软件内回车）、密码/授权、高危终端命令（如 `rm -rf` / `git push --force`）、`Alt+F4`** 时自动挂起。
- 目标位置亮起**琥珀色警示框**，顶部胶囊展开确认栏，你可以**点按钮，也可以直接说「确认」或「取消」**！

---

## 🧠 系统架构一目了然

```mermaid
flowchart LR
    User["👤 用户 (语音 / 双击Esc / 物理鼠标 / 悬浮条)"]
    WB["🧠 WorkBuddy / CodeBuddy (原生多模态大脑 + SKILL.md SOP)"]
    MCP["🔌 skydive-desktop MCP Server (stdio JSON-RPC)"]
    CTRL["⚙️ SkydiveController (会话状态 / 插话队列 / 安全门禁)"]
    VISION["👁️ Vision & UIA SoM (mss 截屏 + 控件数字编号)"]
    VOICE["🎙️ Offline Voice (Silero VAD + SenseVoice + SAPI5 TTS)"]
    ACT["🖱️ Desktop Actions (跨应用键鼠 + 剪贴板中文输入)"]
    GUARD["🛑 TakeoverGuard (pynput 全局急停 + 鼠标抢权检测)"]
    UI["✨ PySide6 Overlay 独立进程 (顶部灵动胶囊 + 透明点击穿透画板)"]

    WB <-->|"MCP Tools + JPEG 截图"| MCP
    MCP <--> CTRL
    CTRL --> VISION
    CTRL --> ACT
    CTRL <--> VOICE
    CTRL <--> GUARD
    CTRL <-->|"Localhost Token TCP JSON-Line"| UI
    User <--> VOICE
    User <--> GUARD
    User <--> UI
```

---

## ⚡ 30 秒极速上手（无需装 WorkBuddy 也能先玩！）

### 1. 克隆并安装环境（推荐 `uv`，不到 1 分钟）

```powershell
git clone https://github.com/doubletooyang/WorkBuddy-Skydive.git
cd WorkBuddy-Skydive

# 创建 Python 3.10+ 虚拟环境并安装依赖
uv venv .venv --python 3.10
uv pip install -e ".[dev]"

# 一键下载 CPU 离线语音模型（Silero VAD ~0.6MB + SenseVoice Int8 ~155MB）
# 国内网络如果 GitHub 较慢，可加 --hf-mirror 自动走镜像！
.\.venv\Scripts\python.exe scripts\setup_models.py
```

### 2. 一键启动「独立实时语音演练模式」

```powershell
.\scripts\launch_demo.ps1
```

> 可选参数：`-Mode guide`（教学模式启动）、`-Mic ptt`（默认按 `F8` 按住说话）、`-NoTts`（静音播报）、`-SmokeTest`（自动冒烟自检）。

启动后屏幕顶部会出现灵动控制条，直接开口试试这些口令（或点 `💬` 输入）：
- 🗣️ **「看屏」 / 「扫描界面」** —— 实时扫描当前窗口控件，在屏幕上画出发光框与箭头
- 🗣️ **「打开记事本」** —— 演示跨软件打开并输入中文（中途随时喊「停」或双击 `Esc` 测试急停！）
- 🗣️ **「测试高危确认」** —— 弹出琥珀色高危确认栏，直接嘴上说「取消」或「确认」
- 🗣️ **「切换教学模式」 / 「切换代操模式」** —— 实时体验只画框引导 vs 自动操作
- 🗣️ **「退出演示」** —— 优雅关闭悬浮窗并退出

---

## 🔌 正式挂载到 WorkBuddy / CodeBuddy

本项目完整符合官方插件目录结构（`.codebuddy-plugin/plugin.json` + `.mcp.json` + `skills/` + `commands/` + `hooks/`），安装 WorkBuddy / CodeBuddy 后一行命令即可加载：

```powershell
# 加载本地插件目录
codebuddy --plugin-dir ".\WorkBuddy-Skydive"

# 可选：校验插件规范
codebuddy plugin validate ".\WorkBuddy-Skydive"
```

进入 WorkBuddy 对话框后，直接发一次指令即可开启连续语音控屏会话：
- `/workbuddy-skydive:start` —— 开启**自动代操 + 实时语音**连续会话
- `/workbuddy-skydive:guide` —— 开启**教学引导模式**（只画绿框教你点，绝不触碰鼠标）
- `/workbuddy-skydive:stop` —— 停止会话并关闭悬浮窗与麦克风

---

## 🛠️ 暴露给 WorkBuddy 的 MCP 工具

| MCP 工具 | 功能说明 |
| --- | --- |
| `skydive_start_session` | 拉起顶部悬浮条、离线 VAD/SenseVoice 语音监听、本地 TTS 与全局急停守卫 |
| `skydive_listen_command` | 阻塞等待用户下一句语音指令或悬浮条文字输入，支撑无手连续语音会话 |
| `skydive_observe_screen` | 捕获高 DPI 桌面截图 + Windows UIA 控件树，返回 SoM 编号摘要与 JPEG 图像 |
| `skydive_perform_action` | 统一桌面动作执行器（自动遵守代操/教学双模式、高危审批、前摇画框与急停拦截） |
| `skydive_annotate_screen` | 在透明悬浮层绘制自定义发光框/脉冲光圈、箭头与步骤气泡 |
| `skydive_clear_annotations` | 清空屏幕标注 |
| `skydive_check_events` | 非阻塞轮询中途语音插话、模式切换与急停事件 |
| `skydive_set_mode` / `skydive_resume` | 动态切换代操/教学、收音模式（VAD/PTT/静音）或从暂停恢复 |
| `skydive_speak` | 本地离线语音播报并刷新顶部胶囊文案 |
| `skydive_list_windows` | 列出所有可见 Windows 应用窗口标题与位置 |
| `skydive_stop_session` | 安全关闭会话、悬浮窗、麦克风与全局监听 |

---

## 🛡️ 安全与防误触设计

- **本地优先**：语音识别与 TTS 全程离线运行，密码输入框（`IsPassword=True`）内容在 UIA 提取阶段即自动脱敏为 `[REDACTED]`。
- **IPC 隔离**：控制端与 PySide6 悬浮窗仅通过 `127.0.0.1` 随机端口 + 一次性随机 Token 鉴权通信，且 `SessionEnd` Hook 确保异常退出不留僵尸窗口。
- **零信任执行**：默认开启高危操作二次确认 + 450ms 动作前高亮预告 + 三重急停，控制权永远在人类手里。

---

## 🧪 运行自动化测试

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pytest -v
.\scripts\launch_demo.ps1 -SmokeTest
```

---

## 🗺️ Roadmap

- [x] WorkBuddy / CodeBuddy 标准插件封装（Manifest + MCP + Skill + Commands + Hooks）
- [x] CPU 离线 Silero VAD + SenseVoice Int8 中英混合识别 + 防回声本地 TTS
- [x] PySide6 透明点击穿透画板 + 顶部灵动岛控制条 + `WDA_EXCLUDEFROMCAPTURE` 截屏隐身
- [x] 教学（Guide）/ 代操（Act）双模式 + 高危语音确认 + 三重急停接管
- [ ] 多显示器独立画板自动跟随跨屏标注
- [ ] 浏览器 DOM 深度增强（搭配 CDP / Playwright 应对复杂 Canvas 网页）
- [ ] 可选接入高速云端 Realtime 语音接口与自定义唤醒词

---

<div align="center">

**觉得好玩或有启发？点个 ⭐ Star 支持一下！欢迎提交 Issue / PR 一起把开源桌面语音控屏做得更丝滑 🚀**

</div>
