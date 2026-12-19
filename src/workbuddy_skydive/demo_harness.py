"""Standalone interactive Skydive experience runner (test voice + overlay + SoM + actions without WorkBuddy)."""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from typing import Any

from .config import OperationMode, SkydiveConfig
from .session_state import SkydiveController


def _setup_logging(cfg: SkydiveConfig) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(cfg.logs_dir / "demo_harness.log", encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def _match_element_by_query(ctrl: SkydiveController, query: str) -> int | None:
    obs = ctrl._last_observation
    if obs is None:
        obs, _ = ctrl.observe_screen(status_text="正在扫描当前窗口控件…")
    # Numeric SoM ID match (e.g., "点3号", "点击 5")
    m = re.search(r"(\d+)", query)
    if m and any(k in query for k in ("号", "编号", "第", "id")):
        eid = int(m.group(1))
        if obs.get_element(eid) is not None:
            return eid

    # Fuzzy match by element name
    q = re.sub(r"(帮我|请|一下|点击|点一下|点开|点|按钮|图标|链接|click)", "", query, flags=re.I).strip().lower()
    if not q:
        return None
    for el in obs.elements:
        if q in el.name.lower() or el.name.lower() in q:
            return el.id
    return None


def _handle_demo_command(ctrl: SkydiveController, text: str) -> bool:
    """Execute built-in local Skydive demo workflows. Return False to exit demo."""
    t = text.strip()
    tl = t.lower()
    print(f"\n[你] {t}", flush=True)

    # 1. Exit demo
    if any(k in tl for k in ("退出演示", "退出控屏", "关闭插件", "结束会话", "quit", "exit")):
        ctrl.speak("好的，正在退出实时控屏演示，再见！", "正在关闭…")
        time.sleep(0.8)
        return False

    # 2. High-risk confirmation test
    if any(k in tl for k in ("高危", "发送消息", "删除文件", "确认支付", "支付演示", "测试确认")):
        obs, _ = ctrl.observe_screen(status_text="准备演示高危操作安全确认…")
        mon_l, mon_t, mon_w, mon_h = obs.monitor_bounds
        cx, cy = mon_l + mon_w // 2, mon_t + mon_h // 2
        res = ctrl.perform_action(
            action_type="click",
            x=cx,
            y=cy,
            step_caption="点击「立即支付 / 发送消息」（高危演练）",
            speak_text="模拟高危操作",
        )
        print(f"[系统] 高危确认结果: {res}", flush=True)
        return True

    # 3. Scan screen & highlight real UIA controls on overlay
    if any(k in tl for k in ("看屏", "扫描", "识别界面", "识别按钮", "看看屏幕", "演示标注", "测试画框")):
        obs, _ = ctrl.observe_screen(include_uia=True, draw_som=True, status_text="正在识别当前窗口可交互控件…")
        print(obs.som_summary_text(), flush=True)
        items: list[dict[str, Any]] = []
        style = "guide" if ctrl.mode == "guide" else "act"
        for el in obs.elements[:6]:
            items.append({
                "bbox": list(el.bbox),
                "badge": f"#{el.id}",
                "caption": el.name[:18],
                "style": style,
                "arrow": el.id == 1,
            })
        if not items:
            mon_l, mon_t, mon_w, mon_h = obs.monitor_bounds
            items.append({
                "bbox": [mon_l + mon_w // 2 - 140, mon_t + mon_h // 2 - 45, mon_l + mon_w // 2 + 140, mon_t + mon_h // 2 + 45],
                "badge": "Skydive",
                "caption": "屏幕居中测试高亮框（高 DPI 对齐验证）",
                "style": style,
                "arrow": True,
            })
        ctrl.show_annotations(items, ttl_sec=8.0)
        msg = f"已识别到 {len(obs.elements)} 个界面控件，并在屏幕高亮了前 {len(items)} 个"
        ctrl.update_status("扫描完成", msg)
        ctrl.speak(msg)
        return True

    # 4. Notepad multi-step showcase
    if any(k in tl for k in ("记事本", "notepad")):
        ctrl.speak("收到，准备打开记事本并演示连续控屏流程", "步骤 1/3：打开记事本")
        r1 = ctrl.perform_action(
            action_type="open_target",
            open_target="notepad",
            step_caption="打开 Windows 记事本",
        )
        if not r1.get("executed") and ctrl.mode == "act":
            print(f"[系统] 步骤 1 中止: {r1}", flush=True)
            return True
        if ctrl.mode == "guide":
            return True

        time.sleep(0.8)
        obs, evs = ctrl.observe_screen(status_text="步骤 2/3：定位记事本编辑区…")
        if evs or ctrl.paused:
            print(f"[系统] 检测到中途打断: {evs}", flush=True)
            return True

        # Find Edit/Document control or focus center of notepad
        edit_id = None
        for el in obs.elements:
            if el.control_type in ("DocumentControl", "EditControl"):
                edit_id = el.id
                break
        demo_text = "你好！这是 WorkBuddy Skydive 离线语音 + 实时控屏插件演示。\n随时可以喊「停」或双击 Esc 接管控制权！"
        r2 = ctrl.perform_action(
            action_type="type_text",
            element_id=edit_id,
            text=demo_text,
            step_caption="在记事本中输入中文演示文本",
            speak_text="正在记事本里输入一段演示文字",
        )
        print(f"[系统] 记事本演示结果: {r2}", flush=True)
        ctrl.clear_annotations()
        if r2.get("executed"):
            ctrl.speak("记事本演示已完成，还需要做什么？", "记事本演示完成 · 继续听你指令")
        return True

    # 5. Open calculator / settings / browser
    for keyword, target, label in (
        ("计算器", "calc", "Windows 计算器"),
        ("设置", "settings", "Windows 系统设置"),
        ("文件管理器", "explorer", "文件资源管理器"),
        ("资源管理器", "explorer", "文件资源管理器"),
        ("浏览器", "https://www.bing.com", "默认浏览器"),
    ):
        if "打开" in tl and keyword in tl:
            res = ctrl.perform_action(
                action_type="open_target",
                open_target=target,
                step_caption=f"打开 {label}",
                speak_text=f"正在打开{label}",
            )
            print(f"[系统] 打开结果: {res}", flush=True)
            return True

    # 6. Click a specific UI element by name or SoM ID
    if any(k in tl for k in ("点击", "点一下", "点开", "点", "click")):
        eid = _match_element_by_query(ctrl, t)
        if eid is not None:
            res = ctrl.perform_action(
                action_type="click",
                element_id=eid,
                step_caption=f"点击控件 #{eid}",
                speak_text=f"正在操作第 {eid} 号控件",
            )
            print(f"[系统] 点击结果: {res}", flush=True)
        else:
            ctrl.speak("没在当前窗口找到对应按钮，先帮你扫描一下屏幕", "未匹配按钮 · 重新扫描中")
            obs, _ = ctrl.observe_screen(status_text="已刷新控件列表，请说控件编号或名称")
            print(obs.som_summary_text(), flush=True)
        return True

    # 7. Type arbitrary text
    m_type = re.match(r"^(?:输入|打字|写一下|写)\s*[:：]?\s*(.+)$", t)
    if m_type:
        content = m_type.group(1).strip()
        res = ctrl.perform_action(
            action_type="type_text",
            text=content,
            step_caption=f"输入文字：「{content[:18]}」",
            speak_text="正在输入文字",
        )
        print(f"[系统] 输入结果: {res}", flush=True)
        return True

    # 8. Scroll
    if any(k in tl for k in ("往下滚", "向下滚", "下拉", "scroll down")):
        ctrl.perform_action(action_type="scroll", scroll_clicks=-480, step_caption="向下滚动页面", speak_text="向下滚动")
        return True
    if any(k in tl for k in ("往上滚", "向上滚", "上拉", "scroll up")):
        ctrl.perform_action(action_type="scroll", scroll_clicks=480, step_caption="向上滚动页面", speak_text="向上滚动")
        return True

    # 9. List windows / switch window
    if any(k in tl for k in ("有哪些窗口", "窗口列表", "打开了什么")):
        wins = [w["title"] for w in ctrl.list_windows()[:8]]
        summary = "当前打开的窗口有：" + "、".join(wins[:4])
        print(f"[系统] {summary}", flush=True)
        ctrl.update_status("可见窗口列表", " | ".join(wins[:4]))
        ctrl.speak(summary)
        return True

    m_focus = re.match(r"^(?:切换到|切到|打开窗口)\s*(.+)$", t)
    if m_focus:
        wname = m_focus.group(1).strip()
        res = ctrl.perform_action(action_type="focus_window", window_title=wname, step_caption=f"切换到窗口「{wname}」")
        print(f"[系统] 切换窗口结果: {res}", flush=True)
        return True

    # Fallback: show heard utterance clearly & remind what demo commands exist
    ctrl.update_status(f"本地演示收到：「{t[:24]}」", "试试说：看屏 / 打开记事本 / 切换教学模式 / 测试高危确认 / 退出演示")
    ctrl.speak("本地演示模式已收到你的语音。装入 WorkBuddy 后可由大模型自由理解任意复杂任务")
    return True


def run_smoke_test(cfg: SkydiveConfig) -> int:
    """Automated non-interactive smoke test for overlay IPC, screen SoM, voice models, and cleanup."""
    ctrl = SkydiveController(cfg)
    print("[smoke] Starting session (overlay=True, voice=True, tts=False)...", flush=True)
    res = ctrl.start_session(mode="guide", mic_mode="muted", tts_enabled=False, launch_overlay=True, enable_voice=True)
    print(f"[smoke] start_session -> {res}", flush=True)
    assert res["ok"], "start_session failed"
    assert res["overlay_connected"], "PySide6 overlay did not connect over IPC"

    obs, _ = ctrl.observe_screen(include_uia=True, draw_som=True, status_text="Smoke Test · 屏幕扫描中")
    print(f"[smoke] Captured {obs.monitor_bounds} -> JPEG {len(obs.image_jpeg_bytes)} bytes, UIA elements={len(obs.elements)}", flush=True)
    assert len(obs.image_jpeg_bytes) > 5000, "Screenshot JPEG unexpectedly small"

    # Show an annotation on screen briefly
    mon_l, mon_t, mon_w, mon_h = obs.monitor_bounds
    ok_ann = ctrl.show_annotations(
        [{
            "bbox": [mon_l + mon_w // 2 - 160, mon_t + mon_h // 2 - 50, mon_l + mon_w // 2 + 160, mon_t + mon_h // 2 + 50],
            "badge": "Smoke Test",
            "caption": "WorkBuddy Skydive 高 DPI 悬浮标注验证",
            "style": "guide",
            "arrow": True,
        }],
        ttl_sec=2.0,
    )
    assert ok_ann, "Failed to send annotation over IPC"
    time.sleep(0.8)

    # Test Guide mode does NOT click
    g_res = ctrl.perform_action(
        action_type="click",
        x=mon_l + mon_w // 2,
        y=mon_t + mon_h // 2,
        step_caption="教学模式安全验证（只画框不点击）",
    )
    print(f"[smoke] guide action -> {g_res}", flush=True)
    assert g_res["mode"] == "guide" and g_res["executed"] is False

    # Test voice utterance routing (mode switch + stop)
    ctrl.handle_user_utterance("切换代操模式", source="smoke")
    assert ctrl.mode == "act"
    ctrl.handle_user_utterance("停下", source="smoke")
    assert ctrl.paused is True

    ctrl.stop_session()
    print("[smoke] PASS — all subsystems verified and torn down cleanly!", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="WorkBuddy Skydive standalone interactive demo")
    parser.add_argument("--mode", choices=("act", "guide"), default="act", help="Initial mode (act or guide)")
    parser.add_argument("--mic", choices=("vad", "ptt", "muted"), default="vad", help="Initial microphone mode")
    parser.add_argument("--no-tts", action="store_true", help="Disable local voice speech feedback")
    parser.add_argument("--smoke-test", action="store_true", help="Run automated non-interactive verification and exit")
    args = parser.parse_args()

    cfg = SkydiveConfig.load()
    _setup_logging(cfg)

    if args.smoke_test:
        return run_smoke_test(cfg)

    ctrl = SkydiveController(cfg)
    print("=" * 68)
    print("  WorkBuddy Skydive · 独立实时语音控屏演示模式")
    print("=" * 68)
    info = ctrl.start_session(
        mode=args.mode,  # type: ignore[arg-type]
        mic_mode=args.mic,  # type: ignore[arg-type]
        tts_enabled=not args.no_tts,
        launch_overlay=True,
        enable_voice=True,
    )
    print(f"启动状态: {info}")
    print("\n你可以直接开口说话，或点击屏幕顶部悬浮条的 💬 输入文字：")
    print("  • 「看屏」 / 「扫描界面」     — 识别当前窗口按钮并在屏幕画 Skydive 高亮框")
    print("  • 「打开记事本」             — 演示打开软件 + 自动输入中文（中途可喊停/双击 Esc）")
    print("  • 「点击 1 号」 / 「点保存」 — 定位并操作（教学模式只画框，代操模式自动点）")
    print("  • 「测试高危确认」           — 触发高危确认横幅，可语音说「确认」或「取消」")
    print("  • 「切换教学模式 / 代操模式」 — 实时切换引导/自动操作")
    print("  • 「停下」 / 双击 Esc / 晃鼠标 — 立刻急停交还控制权")
    print("  • 「退出演示」或按 Ctrl+C     — 关闭悬浮窗并退出\n")

    try:
        while ctrl.is_started:
            res = ctrl.listen_for_command(timeout_sec=15.0)
            if res.get("status") == "stopped":
                break
            if res.get("status") != "received":
                continue
            for ev in res.get("events", []):
                kind = ev.get("kind")
                txt = str(ev.get("text") or "")
                if kind == "interrupt":
                    print(f"[急停接管] {txt} (source={ev.get('source')})", flush=True)
                elif kind == "mode_switched":
                    print(f"[模式切换] 当前模式 -> {ev.get('mode')}", flush=True)
                elif kind == "resume":
                    print("[系统] 已恢复待命", flush=True)
                elif kind == "command":
                    keep_going = _handle_demo_command(ctrl, txt)
                    if not keep_going:
                        return 0
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在退出…")
    finally:
        ctrl.stop_session()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
