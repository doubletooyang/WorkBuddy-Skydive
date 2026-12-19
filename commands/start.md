---
description: 启动 WorkBuddy Skydive 实时语音控屏会话（自动代操模式，支持随时语音插话、切教学模式与双击 Esc 急停）
---

请立即使用 `skydive-flow` 技能启动实时语音控屏会话：
1. 调用 `skydive_start_session(mode="act", mic_mode="vad", tts_enabled=True, launch_overlay=True)`；
2. 确认顶部悬浮控制条和离线语音已就绪；
3. 进入连续的 `skydive_listen_command` → `skydive_observe_screen` → `skydive_perform_action` → 验证闭环，等待用户的语音或悬浮条文字指令。
