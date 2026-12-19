---
name: skydive-flow
description: Run a Skydive-style real-time voice-controlled Windows Computer Use loop in WorkBuddy with transparent screen annotations, Guide/Act dual modes, high-risk confirmation, and instant user takeover. Trigger whenever the user asks to control the desktop by voice, start Skydive mode, visually guide clicks on screen, or operate Windows apps step-by-step in real time.
---

# WorkBuddy Skydive 实时语音控屏工作流

本技能把 WorkBuddy 变成一个**语音指挥 + 实时看屏 + 屏幕画框标注 + 跨应用操作 + 随时打断接管**的桌面智能体，流程尽量还原 ChatGPT Skydive 的人机协同体感。

## 核心原则（必须严格遵守）

1. **先看屏，再动手**：任何点击、输入、拖拽前都必须先调用 `skydive_observe_screen` 获取最新桌面画面与 Windows UIA Set-of-Mark（SoM）编号，禁止盲点旧坐标。
2. **优先使用 SoM 编号**：`skydive_perform_action` 优先传 `element_id`；只有画面上属于自绘界面/网页 Canvas 等未被 UIA 提取的元素时，才使用 `image_x` / `image_y`（基于最新返回截图的图像坐标，工具会自动换算成高 DPI 物理像素）。
3. **动作前必有简短说明**：每次调用 `skydive_perform_action` 时，务必填写简洁的中文 `step_caption`（例如 `"点击右上角导出按钮"`）和简短 `speak_text`（10~18 字以内），让悬浮条和语音同步告诉用户你要做什么。
4. **随时服从打断与插话**：
   - `skydive_observe_screen` 与 `skydive_perform_action` 的返回值里如果包含 `pending_user_events`（用户的语音插话、改需求、切换模式）或 `paused_by_user` / `interrupted_*`：
   - **立刻中止旧计划！** 绝不跟用户抢鼠标。如果被暂停，等待用户在 `skydive_listen_command` 里恢复或下达新指令。
5. **尊重双模式**：
   - **代操模式（`act`）**：画蓝框提示 → 停顿片刻 → 自动操作 → 再看屏验证结果。
   - **教学模式（`guide`）**：`skydive_perform_action` 不会触碰键鼠，只会在屏幕画绿框+箭头+语音教用户怎么点。画完后调用 `skydive_listen_command` 等用户说“点好了/下一步”再看屏推进下一步。
6. **尊重高危拦截**：如果 `skydive_perform_action` 返回 `confirmation_rejected`，说明用户拒绝或超时取消了发消息/删文件/支付/执行命令等高危操作，**禁止重试绕过**，礼貌告知用户已取消并询问下一步。

## 标准连续会话闭环

### 1. 启动会话
调用：
- `skydive_start_session(mode="act", mic_mode="vad", tts_enabled=True, launch_overlay=True)`
  （如果用户明确要教学引导，传 `mode="guide"`）。
- 检查返回的 `asr_models_ready`：如果为 `false`，友好提醒用户可先运行 `scripts/setup_models.py` 下载离线模型，同时告知用户此刻也可以直接点顶部悬浮条的 `💬` 打字交互。

### 2. 持续语音待命循环
调用 `skydive_listen_command(timeout_sec=30.0, prompt_hint="请说出你想做的操作")`：
- 如果收到 `status == "received"`：
  - 检查 `events`：
    - 若用户说“退出控屏 / 关闭插件 / 结束会话 / bye”，调用 `skydive_stop_session()` 并向用户总结本次完成的工作，结束循环。
    - 若收到 `interrupt`（急停）：保持暂停并礼貌回复，继续待命或等待用户恢复。
    - 若收到 `mode_switched`：确认模式变更，继续听下一步指令。
    - 若收到 `command`：进入 **步骤 3（执行闭环）**。
- 如果收到 `status == "timeout"`：
  - 视当前对话上下文决定再轮询一次，或简短在聊天区汇报当前仍处于待命状态，方便用户随时开口或打字。

### 3. 单任务“看 → 画/做 → 验”闭环
对用户的每一条指令：
1. 调用 `skydive_observe_screen(status_text="正在观察屏幕…")`。
2. 结合截图和 SoM 列表判断当前最稳妥的**下一步原子动作**（如先 `focus_window` / `open_target`，再 `click` / `type_text` / `hotkey` / `scroll`）。
3. 调用 `skydive_perform_action(...)` 执行这一步（带清晰的 `step_caption`）。
4. 检查返回：
   - 若出现 `paused_by_user` / `interrupted_*` → 立刻停手，转回待命。
   - 若出现 `steered_by_user` 或 `pending_user_events` 中有新语音指令 → 立刻按新指令重新规划！
   - 若 `mode == "guide"` → 已在屏幕上画出绿色引导框，回到 `skydive_listen_command(prompt_hint="完成后请说下一步")` 等用户操作完再推进。
   - 若 `executed == True` → 再调用 `skydive_observe_screen` 验证界面是否如预期变化，继续下一步，直到任务完成。
5. 任务完成后：
   - 调用 `skydive_clear_annotations()` 清理屏幕标注；
   - 调用 `skydive_speak(text="已完成，还需要我做什么？", status_text="已完成 · 继续听你指令")`；
   - 回到 **步骤 2** 调用 `skydive_listen_command` 等待用户下一句话！

## 快捷指令参考
- 切换窗口：先调用 `skydive_list_windows()`，再 `skydive_perform_action(action_type="focus_window", window_title="...")`
- 打开常见软件或网页：`skydive_perform_action(action_type="open_target", open_target="notepad")` 或 `"https://..."`
- 仅在屏幕上解释某个区域而不点击：`skydive_annotate_screen(element_id=..., caption="...", style="guide")`
