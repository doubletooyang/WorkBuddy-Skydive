"""Official WorkBuddy / CodeBuddy stdio MCP server for Skydive-style voice + Computer Use."""

from __future__ import annotations

import atexit
import base64
import json
import logging
import sys
from typing import Any

from .config import MicMode, OperationMode, SkydiveConfig
from .session_state import SkydiveController

# Compatibility shim supporting both mcp>=2.0 (MCPServer) and mcp<2.0 (FastMCP)
try:
    from mcp.server.mcpserver import MCPServer as _BaseMCPServer  # type: ignore
except ImportError:  # pragma: no cover
    from mcp.server.fastmcp import FastMCP as _BaseMCPServer  # type: ignore

from mcp import types as mcp_types


def _configure_logging(cfg: SkydiveConfig) -> None:
    """Route all logs to file + stderr only; stdout is strictly reserved for MCP stdio JSON-RPC."""
    log_file = cfg.logs_dir / "mcp_server.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stderr),
        ],
    )


_config = SkydiveConfig.load()
_configure_logging(_config)
controller = SkydiveController(_config)

atexit.register(lambda: controller.stop_session() if controller.is_started else None)

mcp = _BaseMCPServer(
    name="skydive-desktop",
    instructions=(
        "Skydive-style voice + real-time Windows Computer Use server for WorkBuddy. "
        "Follow the skydive-flow skill: start_session -> listen_command -> observe_screen -> "
        "perform_action (with Guide/Act modes and automatic high-risk confirmation) -> verify -> loop."
    ),
)


def _json_str(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def skydive_start_session(
    mode: OperationMode = "act",
    mic_mode: MicMode = "vad",
    tts_enabled: bool = True,
    launch_overlay: bool = True,
    enable_voice: bool = True,
) -> str:
    """Start the Skydive voice + desktop overlay session (top floating capsule, VAD/SenseVoice mic, TTS, takeover guard)."""
    return _json_str(
        controller.start_session(
            mode=mode,
            mic_mode=mic_mode,
            tts_enabled=tts_enabled,
            launch_overlay=launch_overlay,
            enable_voice=enable_voice,
        )
    )


@mcp.tool()
def skydive_stop_session() -> str:
    """Stop the active Skydive session and close the floating overlay, microphone, and takeover listener."""
    return _json_str(controller.stop_session())


@mcp.tool()
def skydive_get_status() -> str:
    """Return current session mode (act/guide), mic mode, pause/interrupt status, and queued voice events."""
    return _json_str(controller.get_status())


@mcp.tool()
def skydive_set_mode(
    mode: OperationMode | None = None,
    mic_mode: MicMode | None = None,
    tts_enabled: bool | None = None,
) -> str:
    """Switch between 'act' (auto execute) and 'guide' (annotate only), mic mode ('vad'/'ptt'/'muted'), or TTS."""
    return _json_str(controller.set_mode(mode=mode, mic_mode=mic_mode, tts_enabled=tts_enabled))


@mcp.tool()
def skydive_resume() -> str:
    """Clear emergency takeover pause and resume the session."""
    return _json_str(controller.resume())


@mcp.tool()
def skydive_listen_command(timeout_sec: float = 30.0, prompt_hint: str = "") -> str:
    """Wait for the user's next spoken voice instruction (SenseVoice offline ASR) or capsule text input."""
    return _json_str(controller.listen_for_command(timeout_sec=timeout_sec, prompt_hint=prompt_hint))


@mcp.tool()
def skydive_check_events() -> str:
    """Non-blocking poll for any mid-task voice steering, mode changes, or emergency takeover events."""
    return _json_str({"events": controller.drain_events(), "status": controller.get_status()})


@mcp.tool()
def skydive_observe_screen(
    include_uia: bool = True,
    draw_som: bool = True,
    status_text: str = "正在观察屏幕…",
) -> list[Any]:
    """Capture desktop screenshot with Windows UIA Set-of-Mark numbered badges; returns structured summary + JPEG image."""
    obs, pending_events = controller.observe_screen(
        include_uia=include_uia,
        draw_som=draw_som,
        status_text=status_text,
    )
    meta_lines = [obs.som_summary_text()]
    if pending_events:
        meta_lines.append(
            "\n[MID-TASK USER EVENTS RECEIVED]\n" + json.dumps(pending_events, ensure_ascii=False)
        )
    if controller.paused or controller.takeover.is_interrupted:
        meta_lines.append(
            f"\n[PAUSED BY USER TAKEOVER] {controller.takeover.interrupt_reason}"
        )

    b64_img = base64.b64encode(obs.image_jpeg_bytes).decode("ascii")
    return [
        mcp_types.TextContent(type="text", text="\n".join(meta_lines)),
        mcp_types.ImageContent(type="image", data=b64_img, mimeType="image/jpeg"),
    ]


@mcp.tool()
def skydive_annotate_screen(
    element_id: int | None = None,
    bbox: list[int] | None = None,
    point: list[int] | None = None,
    caption: str = "",
    badge: str = "",
    style: str = "act",
    arrow: bool = True,
    duration_sec: float = 6.0,
) -> str:
    """Draw a glowing Skydive box/ring, animated arrow, and step pill directly on the transparent desktop overlay."""
    resolved_bbox = bbox
    resolved_point = point
    if element_id is not None and controller._last_observation is not None:
        el = controller._last_observation.get_element(int(element_id))
        if el is not None:
            resolved_bbox = list(el.bbox)
    item: dict[str, Any] = {
        "style": style,
        "caption": caption,
        "badge": badge,
        "arrow": arrow,
    }
    if resolved_bbox and len(resolved_bbox) == 4:
        item["bbox"] = resolved_bbox
    elif resolved_point and len(resolved_point) == 2:
        item["point"] = resolved_point
    else:
        return _json_str({"ok": False, "error": "Provide element_id, bbox=[l,t,r,b], or point=[x,y]"})

    ok = controller.show_annotations([item], ttl_sec=duration_sec)
    return _json_str({"ok": ok, "annotation": item})


@mcp.tool()
def skydive_clear_annotations() -> str:
    """Clear all visual boxes and arrows from the transparent desktop overlay."""
    return _json_str({"ok": controller.clear_annotations()})


@mcp.tool()
def skydive_perform_action(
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
) -> str:
    """Execute (Act mode) or visually coach (Guide mode) a Windows desktop action with automatic high-risk confirmation.

    action_type: click | double_click | right_click | move | drag | scroll | type_text | hotkey | focus_window | open_target
    Prefer element_id from the latest skydive_observe_screen SoM table; fallback to (image_x, image_y) or physical (x, y).
    """
    return _json_str(
        controller.perform_action(
            action_type=action_type,
            element_id=element_id,
            x=x,
            y=y,
            image_x=image_x,
            image_y=image_y,
            to_x=to_x,
            to_y=to_y,
            text=text,
            keys=keys,
            scroll_clicks=scroll_clicks,
            window_title=window_title,
            open_target=open_target,
            step_caption=step_caption,
            speak_text=speak_text,
            press_enter=press_enter,
            clear_first=clear_first,
        )
    )


@mcp.tool()
def skydive_speak(text: str, status_text: str = "") -> str:
    """Speak a brief offline TTS status update and optionally update the top floating capsule banner."""
    return _json_str(controller.speak(text=text, status_text=status_text))


@mcp.tool()
def skydive_list_windows() -> str:
    """List visible Windows application windows with their titles and physical bounding boxes."""
    return _json_str({"windows": controller.list_windows()})


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
