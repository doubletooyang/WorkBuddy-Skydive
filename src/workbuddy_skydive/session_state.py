"""Central thread-safe session controller uniting voice, overlay IPC, takeover guard, vision, and actions."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .actions import ActionInterruptedError, DesktopActionExecutor
from .config import MicMode, OperationMode, SkydiveConfig
from .ipc import OverlayBridgeServer
from .safety import (
    assess_action_risk,
    is_stop_utterance,
    parse_confirmation_utterance,
    parse_mode_switch_utterance,
)
from .takeover import TakeoverGuard
from .vision import ScreenObservation, capture_screen_observation, list_visible_windows
from .voice import LocalTTSEngine, OfflineVoiceEngine

logger = logging.getLogger("workbuddy_skydive.session")


@dataclass
class PendingConfirmation:
    summary: str
    reason: str
    category: str
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool | None = None
    source: str = ""


class SkydiveController:
    """Orchestrates a Skydive-style voice + Computer Use session for WorkBuddy or Demo Harness."""

    def __init__(self, config: SkydiveConfig | None = None) -> None:
        self.config = config or SkydiveConfig.load()
        self._lock = threading.RLock()

        self._started = False
        self._mode: OperationMode = self.config.default_mode
        self._mic_mode: MicMode = self.config.mic_mode
        self._paused = False
        self._status_text = "WorkBuddy Skydive · 待命"
        self._sub_text = "直接说话或点 💬 输入指令 · 双击 Esc 随时接管"
        self._last_heard = ""
        self._step_counter = 0

        self._last_observation: ScreenObservation | None = None
        self._pending_confirm: PendingConfirmation | None = None
        self._command_queue: deque[dict[str, Any]] = deque()
        self._command_event = threading.Event()

        # Subsystems
        self.takeover = TakeoverGuard(
            self.config,
            on_interrupt=self._on_takeover_interrupt,
            on_ptt_change=self._on_global_ptt_change,
        )
        self.actions = DesktopActionExecutor(takeover_guard=self.takeover)
        self.tts = LocalTTSEngine(
            enabled=self.config.tts_enabled,
            on_speaking_change=self._on_tts_speaking_change,
        )
        self.voice = OfflineVoiceEngine(
            self.config,
            on_utterance=self._on_voice_utterance,
            on_level=self._on_audio_level,
        )
        self.overlay = OverlayBridgeServer(
            self.config,
            on_ui_event=self._on_ui_event,
        )

    @property
    def is_started(self) -> bool:
        return self._started

    @property
    def mode(self) -> OperationMode:
        with self._lock:
            return self._mode

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def start_session(
        self,
        mode: OperationMode | None = None,
        mic_mode: MicMode | None = None,
        tts_enabled: bool | None = None,
        launch_overlay: bool = True,
        enable_voice: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if mode in ("act", "guide"):
                self._mode = mode
            if mic_mode in ("vad", "ptt", "muted"):
                self._mic_mode = mic_mode
            if tts_enabled is not None:
                self.tts.enabled = bool(tts_enabled)
            self._paused = False
            self._step_counter = 0
            self.takeover.clear_interrupt()

        self.tts.start()
        self.takeover.start()

        overlay_ok = False
        if launch_overlay:
            overlay_ok = self.overlay.launch_overlay(wait_timeout=6.0)

        voice_ok, voice_msg = (False, "语音未启用")
        if enable_voice:
            self.voice.set_mic_mode(self._mic_mode)
            voice_ok, voice_msg = self.voice.start()

        self._started = True
        mode_cn = "教学引导" if self._mode == "guide" else "自动代操"
        self.update_status(
            f"Skydive 已就绪 · {mode_cn}模式",
            voice_msg if not self.voice.models_ready else "开口说话或点 💬 输入指令 · 双击 Esc 急停",
        )
        self.tts.speak(f"实时控屏已开启，当前是{mode_cn}模式，请说指令")

        return {
            "ok": True,
            "mode": self._mode,
            "mic_mode": self._mic_mode,
            "tts_enabled": self.tts.enabled,
            "overlay_connected": overlay_ok,
            "voice_started": voice_ok,
            "asr_models_ready": self.voice.models_ready,
            "vad_ready": self.voice.vad_ready,
            "voice_message": voice_msg,
        }

    def stop_session(self) -> dict[str, Any]:
        self._started = False
        self.takeover.set_task_active(False)
        self._cancel_pending_confirm("session_stopped")
        self.clear_annotations()
        self.voice.stop()
        self.takeover.stop()
        self.tts.stop()
        self.overlay.stop()
        self._command_event.set()
        return {"ok": True, "status": "stopped"}

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "started": self._started,
                "mode": self._mode,
                "mic_mode": self._mic_mode,
                "paused": self._paused,
                "interrupted": self.takeover.is_interrupted,
                "interrupt_reason": self.takeover.interrupt_reason,
                "overlay_connected": self.overlay.is_connected,
                "asr_models_ready": self.voice.models_ready,
                "vad_ready": self.voice.vad_ready,
                "tts_enabled": self.tts.enabled,
                "status_text": self._status_text,
                "sub_text": self._sub_text,
                "last_heard": self._last_heard,
                "pending_commands": len(self._command_queue),
                "has_pending_confirm": self._pending_confirm is not None,
            }

    def set_mode(
        self,
        mode: OperationMode | None = None,
        mic_mode: MicMode | None = None,
        tts_enabled: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if mode in ("act", "guide"):
                self._mode = mode
            if mic_mode in ("vad", "ptt", "muted"):
                self._mic_mode = mic_mode
                self.voice.set_mic_mode(mic_mode)
            if tts_enabled is not None:
                self.tts.enabled = bool(tts_enabled)
        self._push_overlay_state()
        return self.get_status()

    def resume(self) -> dict[str, Any]:
        with self._lock:
            self._paused = False
            self.takeover.clear_interrupt()
            mode_cn = "教学引导" if self._mode == "guide" else "自动代操"
            self._status_text = f"已恢复 · {mode_cn}模式"
            self._sub_text = "请继续说话或下达下一步指令"
        self._push_overlay_state()
        self.tts.speak("已恢复，请说下一步")
        return self.get_status()

    def update_status(self, status_text: str, sub_text: str | None = None) -> None:
        with self._lock:
            self._status_text = status_text
            if sub_text is not None:
                self._sub_text = sub_text
        self._push_overlay_state()

    def _push_overlay_state(self) -> None:
        with self._lock:
            pending = None
            if self._pending_confirm is not None:
                pending = {
                    "summary": self._pending_confirm.summary,
                    "reason": self._pending_confirm.reason,
                    "category": self._pending_confirm.category,
                }
            payload = {
                "type": "state_update",
                "mode": self._mode,
                "mic_mode": self._mic_mode,
                "paused": self._paused,
                "status_text": self._status_text,
                "sub_text": self._sub_text,
                "pending_confirm": pending,
            }
        self.overlay.send(payload)

    def show_annotations(self, items: list[dict[str, Any]], ttl_sec: float | None = 6.0) -> bool:
        return self.overlay.send({"type": "annotations", "items": items, "ttl_sec": ttl_sec})

    def clear_annotations(self) -> bool:
        return self.overlay.send({"type": "clear_annotations"})

    def speak(self, text: str, status_text: str = "") -> dict[str, Any]:
        if status_text:
            self.update_status(status_text)
        self.tts.speak(text)
        return {"ok": True, "spoken": text}

    # --- Event & Interrupt Queue ---

    def _enqueue_event(self, kind: str, text: str = "", source: str = "voice", **extra: Any) -> None:
        item = {"kind": kind, "text": text, "source": source, "timestamp": time.time()}
        item.update(extra)
        with self._lock:
            self._command_queue.append(item)
            self._command_event.set()

    def drain_events(self) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._command_queue)
            self._command_queue.clear()
            self._command_event.clear()
            return items

    def listen_for_command(self, timeout_sec: float = 30.0, prompt_hint: str = "") -> dict[str, Any]:
        """Wait for the next spoken voice command or capsule text command."""
        if not self._started:
            self.start_session()

        self.takeover.set_task_active(False)

        # Return immediately if an instruction is already waiting in the queue
        existing = self.drain_events()
        if existing:
            return {"status": "received", "events": existing, "session": self.get_status()}

        mode_cn = "教学引导" if self._mode == "guide" else "自动代操"
        if prompt_hint:
            self.update_status(f"监听中（{mode_cn}）· {prompt_hint}", "开口说话或点 💬 输入 · 双击 Esc 暂停")
        elif not self._paused:
            self.update_status(f"正在听你说话（{mode_cn}）…", "开口下指令 · 说「教学模式/代操模式」随时切换")

        deadline = time.monotonic() + max(0.5, float(timeout_sec))
        while time.monotonic() < deadline:
            if not self._started:
                return {"status": "stopped", "events": [], "session": self.get_status()}
            remaining = max(0.05, min(0.4, deadline - time.monotonic()))
            signaled = self._command_event.wait(timeout=remaining)
            if signaled:
                events = self.drain_events()
                if events:
                    return {"status": "received", "events": events, "session": self.get_status()}

        return {
            "status": "timeout",
            "message": "本轮等待未收到新语音或文字指令，可继续调用 skydive_listen_command 保持待命。",
            "events": [],
            "session": self.get_status(),
        }

    # --- Internal Callbacks ---

    def _on_tts_speaking_change(self, speaking: bool) -> None:
        self.voice.set_tts_speaking(speaking)

    def _on_audio_level(self, level: float) -> None:
        if self.overlay.is_connected:
            self.overlay.send({"type": "audio_level", "level": round(float(level), 3)})

    def _on_global_ptt_change(self, pressed: bool) -> None:
        if self._mic_mode == "ptt":
            self.voice.set_ptt_pressed(pressed)
            if pressed:
                self.update_status("正在按住说话 (F8)…", "松开 F8 立即识别")

    def _on_takeover_interrupt(self, source: str, reason: str) -> None:
        with self._lock:
            self._paused = True
            self._status_text = "已暂停 · 控制权已交还给你"
            self._sub_text = reason
        self._cancel_pending_confirm(source)
        self.clear_annotations()
        self.tts.clear_pending()
        self._push_overlay_state()
        self.tts.speak("已暂停，控制权交给你")
        self._enqueue_event("interrupt", text=reason, source=source)

    def _cancel_pending_confirm(self, source: str) -> None:
        with self._lock:
            pc = self._pending_confirm
            if pc is not None:
                pc.approved = False
                pc.source = source
                pc.event.set()
                self._pending_confirm = None

    def _resolve_pending_confirm(self, approved: bool, source: str) -> bool:
        with self._lock:
            pc = self._pending_confirm
            if pc is None:
                return False
            pc.approved = approved
            pc.source = source
            pc.event.set()
            self._pending_confirm = None
        self._push_overlay_state()
        return True

    def handle_user_utterance(self, text: str, source: str = "voice") -> None:
        """Process a recognized voice utterance or capsule text command immediately."""
        clean = (text or "").strip()
        if not clean:
            return
        with self._lock:
            self._last_heard = clean

        # 1. Resolve pending high-risk confirmation first
        if self._pending_confirm is not None:
            decision = parse_confirmation_utterance(clean)
            if decision is not None:
                self._resolve_pending_confirm(decision, source)
                self.update_status(
                    "已确认，准备执行" if decision else "已取消该高危操作",
                    f"收到（{source}）：「{clean}」",
                )
                return

        # 2. Immediate voice stop / pause
        if is_stop_utterance(clean):
            self.takeover.trigger_interrupt("voice_stop", f"收到停止指令：「{clean}」")
            return

        # 3. Live mode switch ("教学模式" / "代操模式")
        switched = parse_mode_switch_utterance(clean)
        if switched is not None:
            with self._lock:
                self._mode = switched
                self._paused = False
                self.takeover.clear_interrupt()
            mode_cn = "教学引导模式（只画框教你点）" if switched == "guide" else "自动代操模式"
            self.update_status(f"已切换到{mode_cn}", f"收到：「{clean}」")
            self.tts.speak(f"已切换到{mode_cn}")
            self._enqueue_event("mode_switched", text=clean, source=source, mode=switched)
            return

        # 4. Normal instruction or mid-task steering (also auto-resumes if user gives a fresh command)
        with self._lock:
            was_paused = self._paused
            if was_paused:
                self._paused = False
                self.takeover.clear_interrupt()
            self._sub_text = f"刚刚收到：「{clean}」"
        self._push_overlay_state()
        self._enqueue_event("command", text=clean, source=source, resumed_from_pause=was_paused)

    def _on_voice_utterance(self, text: str) -> None:
        self.handle_user_utterance(text, source="voice")

    def _on_ui_event(self, msg: dict[str, Any]) -> None:
        ev = msg.get("event")
        if ev == "emergency_stop":
            self.takeover.trigger_interrupt("capsule_button", "点击了悬浮条急停按钮")
        elif ev == "resume":
            self.resume()
            self._enqueue_event("resume", text="用户点击恢复继续", source="capsule")
        elif ev == "set_mode":
            new_mode = msg.get("mode")
            if new_mode in ("act", "guide"):
                self.set_mode(mode=new_mode)
                mode_cn = "教学引导模式" if new_mode == "guide" else "自动代操模式"
                self.update_status(f"已切换到{mode_cn}")
                self.tts.speak(f"已切换到{mode_cn}")
                self._enqueue_event("mode_switched", text=f"切换到{mode_cn}", source="capsule", mode=new_mode)
        elif ev == "set_mic_mode":
            mm = msg.get("mic_mode")
            if mm in ("vad", "ptt", "muted"):
                self.set_mode(mic_mode=mm)
        elif ev == "ptt_state":
            self.voice.set_ptt_pressed(bool(msg.get("pressed")))
        elif ev == "user_text":
            self.handle_user_utterance(str(msg.get("text") or ""), source="capsule_text")
        elif ev == "confirm_response":
            approved = bool(msg.get("approved"))
            self._resolve_pending_confirm(approved, source="capsule_button")

    # --- Vision + Actions ---

    def observe_screen(
        self,
        include_uia: bool = True,
        draw_som: bool = True,
        status_text: str = "正在看屏分析界面…",
    ) -> tuple[ScreenObservation, list[dict[str, Any]]]:
        self.update_status(status_text)
        obs = capture_screen_observation(
            monitor_index=1,
            max_width=self.config.capture_max_width,
            include_uia=include_uia,
            draw_som=draw_som,
            max_som_elements=self.config.max_som_elements,
        )
        with self._lock:
            self._last_observation = obs
        pending_events = self.drain_events()
        return obs, pending_events

    def _resolve_target(
        self,
        element_id: int | None,
        x: int | None,
        y: int | None,
        image_x: int | None,
        image_y: int | None,
    ) -> tuple[tuple[int, int] | None, tuple[int, int, int, int] | None, str]:
        obs = self._last_observation
        if element_id is not None and obs is not None:
            el = obs.get_element(int(element_id))
            if el is not None:
                return el.center, el.bbox, f"{el.control_type.replace('Control', '')}「{el.name}」"
        if x is not None and y is not None:
            px, py = int(x), int(y)
            return (px, py), (px - 22, py - 22, px + 22, py + 22), f"坐标({px}, {py})"
        if image_x is not None and image_y is not None and obs is not None:
            px, py = obs.image_to_physical(int(image_x), int(image_y))
            return (px, py), (px - 22, py - 22, px + 22, py + 22), f"坐标({px}, {py})"
        return None, None, ""

    def perform_action(
        self,
        action_type: str,
        element_id: int | None = None,
        x: int | None = None,
        y: int | None = None,
        image_x: int | None = None,
        image_y: int | None = None,
        to_x: int | None = None,
        to_y: int | None = None,
        text: str = "",
        keys: list[str] | None = None,
        scroll_clicks: int = 0,
        window_title: str = "",
        open_target: str = "",
        step_caption: str = "",
        speak_text: str = "",
        press_enter: bool = False,
        clear_first: bool = False,
        confirm_timeout_sec: float = 45.0,
    ) -> dict[str, Any]:
        """Run a Skydive-telegraphed desktop action with Guide/Act mode, safety gate, and takeover guard."""
        if not self._started:
            self.start_session()

        # Check interruption / queued user steering before acting
        pending_before = self.drain_events()
        if self._paused or self.takeover.is_interrupted:
            return {
                "ok": False,
                "executed": False,
                "status": "paused_by_user",
                "reason": self.takeover.interrupt_reason or "当前处于暂停接管状态",
                "pending_user_events": pending_before,
            }
        # If user already spoke a brand new command mid-task, return it immediately so WorkBuddy can steer!
        if any(e.get("kind") in ("command", "interrupt") for e in pending_before):
            return {
                "ok": False,
                "executed": False,
                "status": "steered_by_user",
                "message": "执行前收到用户新的语音/文字插话，请先按新指令调整。",
                "pending_user_events": pending_before,
            }

        pt, bbox, target_label = self._resolve_target(element_id, x, y, image_x, image_y)
        active_win = self._last_observation.active_window_title if self._last_observation else ""
        self._step_counter += 1
        badge = f"第 {self._step_counter} 步"
        caption = step_caption.strip() or f"{action_type} {target_label or window_title or open_target}".strip()

        # Guide mode: ONLY highlight & coach the user — never touch mouse/keyboard!
        if self._mode == "guide":
            ann: dict[str, Any] = {
                "style": "guide",
                "badge": f"👆 {badge}",
                "caption": caption,
                "arrow": True,
            }
            if bbox is not None:
                ann["bbox"] = list(bbox)
            elif pt is not None:
                ann["point"] = list(pt)
            if "bbox" in ann or "point" in ann:
                self.show_annotations([ann], ttl_sec=12.0)

            self.update_status(f"教学引导 · {badge}", caption)
            self.tts.speak(speak_text or f"请按屏幕绿色提示操作：{caption}")
            return {
                "ok": True,
                "executed": False,
                "mode": "guide",
                "status": "guided_on_screen",
                "target": target_label,
                "caption": caption,
                "message": "当前为教学引导模式，已在屏幕高亮标注并语音提示用户自行操作。",
                "pending_user_events": self.drain_events(),
            }

        # Act mode: check high-risk confirmation gate (inspect both UI label and step caption)
        combined_target_label = " ".join(
            part for part in (target_label, step_caption, window_title, open_target) if part
        )
        risk = assess_action_risk(
            action_type=action_type,
            target_label=combined_target_label,
            text=text,
            hotkey=keys,
            active_window_title=active_win,
        )

        if risk.requires_confirmation and self.config.confirm_high_risk:
            if bbox is not None or pt is not None:
                warn_ann: dict[str, Any] = {
                    "style": "warning",
                    "badge": "⚠️ 高危确认",
                    "caption": caption,
                    "arrow": True,
                }
                if bbox is not None:
                    warn_ann["bbox"] = list(bbox)
                else:
                    warn_ann["point"] = list(pt)  # type: ignore[arg-type]
                self.show_annotations([warn_ann], ttl_sec=confirm_timeout_sec)

            pc = PendingConfirmation(summary=caption, reason=risk.reason, category=risk.category)
            with self._lock:
                self._pending_confirm = pc
                self._status_text = f"⚠️ 等待高危确认 · {caption}"
                self._sub_text = f"{risk.reason} — 点按钮或说「确认/取消」"
            self._push_overlay_state()
            self.tts.speak(f"高危操作确认：{caption}。请说确认或取消")

            decided = pc.event.wait(timeout=confirm_timeout_sec)
            with self._lock:
                if self._pending_confirm is pc:
                    self._pending_confirm = None
            self._push_overlay_state()

            if not decided or not pc.approved:
                self.clear_annotations()
                reason = "用户取消了高危操作" if decided else "高危操作确认超时，已自动取消"
                self.update_status("已安全拦截高危操作", reason)
                self.tts.speak("好的，已取消该操作")
                return {
                    "ok": False,
                    "executed": False,
                    "status": "confirmation_rejected",
                    "risk": {"category": risk.category, "reason": risk.reason},
                    "message": reason,
                    "pending_user_events": self.drain_events(),
                }

        # Show pre-action cyan telegraph box & wait briefly (checking interrupts)
        if bbox is not None or pt is not None:
            act_ann: dict[str, Any] = {
                "style": "act",
                "badge": badge,
                "caption": caption,
                "arrow": True,
            }
            if bbox is not None:
                act_ann["bbox"] = list(bbox)
            else:
                act_ann["point"] = list(pt)  # type: ignore[arg-type]
            self.show_annotations([act_ann], ttl_sec=4.0)

        self.update_status(f"执行中 · {badge}", caption)
        if speak_text:
            self.tts.speak(speak_text)

        # Telegraph delay so human can see the box before cursor moves
        delay_sec = max(0.0, self.config.pre_action_highlight_ms / 1000.0)
        end_t = time.monotonic() + delay_sec
        while time.monotonic() < end_t:
            if self._paused or self.takeover.is_interrupted:
                self.clear_annotations()
                return {
                    "ok": False,
                    "executed": False,
                    "status": "interrupted_before_action",
                    "reason": self.takeover.interrupt_reason,
                    "pending_user_events": self.drain_events(),
                }
            time.sleep(0.04)

        # Execute the real Windows action under TakeoverGuard monitoring
        self.takeover.set_task_active(True)
        try:
            res = self._dispatch_action(
                action_type=action_type,
                pt=pt,
                to_x=to_x,
                to_y=to_y,
                text=text,
                keys=keys,
                scroll_clicks=scroll_clicks,
                window_title=window_title,
                open_target=open_target,
                press_enter=press_enter,
                clear_first=clear_first,
            )
        except ActionInterruptedError as exc:
            self.clear_annotations()
            return {
                "ok": False,
                "executed": False,
                "status": "interrupted_mid_action",
                "reason": str(exc),
                "pending_user_events": self.drain_events(),
            }
        finally:
            self.takeover.set_task_active(False)

        time.sleep(0.12)
        return {
            "ok": bool(res.get("ok", True)),
            "executed": True,
            "mode": "act",
            "step": self._step_counter,
            "target": target_label,
            "result": res,
            "pending_user_events": self.drain_events(),
        }

    def _dispatch_action(
        self,
        action_type: str,
        pt: tuple[int, int] | None,
        to_x: int | None,
        to_y: int | None,
        text: str,
        keys: list[str] | None,
        scroll_clicks: int,
        window_title: str,
        open_target: str,
        press_enter: bool,
        clear_first: bool,
    ) -> dict[str, Any]:
        at = action_type.strip().lower()
        if at == "click":
            if pt is None:
                return {"ok": False, "error": "click requires element_id or (x, y) / (image_x, image_y)"}
            return self.actions.click(pt[0], pt[1], button="left", clicks=1)
        if at == "double_click":
            if pt is None:
                return {"ok": False, "error": "double_click requires element_id or coordinates"}
            return self.actions.click(pt[0], pt[1], button="left", clicks=2)
        if at == "right_click":
            if pt is None:
                return {"ok": False, "error": "right_click requires element_id or coordinates"}
            return self.actions.click(pt[0], pt[1], button="right", clicks=1)
        if at == "move":
            if pt is None:
                return {"ok": False, "error": "move requires coordinates"}
            self.actions.move_smooth(pt[0], pt[1])
            return {"ok": True, "action": "move", "x": pt[0], "y": pt[1]}
        if at == "drag":
            if pt is None or to_x is None or to_y is None:
                return {"ok": False, "error": "drag requires start (x, y) and (to_x, to_y)"}
            return self.actions.drag(pt[0], pt[1], int(to_x), int(to_y))
        if at == "scroll":
            return self.actions.scroll(scroll_clicks, x=pt[0] if pt else None, y=pt[1] if pt else None)
        if at == "type_text":
            if pt is not None:
                self.actions.click(pt[0], pt[1], button="left", clicks=1, glide_duration=0.14)
                time.sleep(0.06)
            return self.actions.type_text(text, press_enter=press_enter, clear_first=clear_first)
        if at in ("hotkey", "key_press"):
            return self.actions.hotkey(keys or ([text] if text else []))
        if at == "focus_window":
            return self.actions.focus_window(window_title or text)
        if at == "open_target":
            return self.actions.open_target(open_target or text)
        return {"ok": False, "error": f"Unknown action_type: {action_type!r}"}

    def list_windows(self) -> list[dict[str, Any]]:
        return list_visible_windows(limit=25)
