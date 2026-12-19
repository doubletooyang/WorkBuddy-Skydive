---
description: 启动 WorkBuddy Skydive 教学引导模式（只画绿色高亮框、箭头并语音教你操作，绝不代点鼠标）
---

请立即使用 `skydive-flow` 技能以**教学引导模式（Guide）**启动会话：
1. 调用 `skydive_start_session(mode="guide", mic_mode="vad", tts_enabled=True, launch_overlay=True)`；
2. 告知用户当前只会用绿色高亮框、箭头和语音指引操作，不会触碰鼠标键盘；
3. 开始调用 `skydive_listen_command` 倾听用户想学或想找的功能，逐步用屏幕标注引导完成。
