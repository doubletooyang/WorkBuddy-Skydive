"""Tests for WorkBuddy plugin manifests and real stdio MCP JSON-RPC communication."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def test_plugin_manifests_valid() -> None:
    plugin_json = json.loads((ROOT / ".codebuddy-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_json["name"] == "workbuddy-skydive"
    assert plugin_json["version"]
    assert plugin_json["description"]

    mcp_json = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
    assert "skydive-desktop" in mcp_json["mcpServers"]
    assert "${CODEBUDDY_PLUGIN_ROOT}" in " ".join(mcp_json["mcpServers"]["skydive-desktop"]["args"])

    hooks_json = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert "SessionEnd" in hooks_json["hooks"]

    skill_md = (ROOT / "skills" / "skydive-flow" / "SKILL.md").read_text(encoding="utf-8")
    assert "skydive_start_session" in skill_md
    assert "skydive_listen_command" in skill_md


def test_mcp_stdio_roundtrip() -> None:
    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "workbuddy_skydive.mcp_server"],
            cwd=str(ROOT),
            env={"PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_res = await session.list_tools()
                names = {t.name for t in tools_res.tools}
                expected = {
                    "skydive_start_session",
                    "skydive_stop_session",
                    "skydive_listen_command",
                    "skydive_observe_screen",
                    "skydive_perform_action",
                    "skydive_annotate_screen",
                    "skydive_set_mode",
                    "skydive_speak",
                    "skydive_list_windows",
                }
                assert expected.issubset(names), f"Missing tools: {expected - names}"

                status_res = await session.call_tool("skydive_get_status", {})
                assert status_res.content
                status_data = json.loads(status_res.content[0].text)
                assert status_data["started"] is False

                win_res = await session.call_tool("skydive_list_windows", {})
                win_data = json.loads(win_res.content[0].text)
                assert isinstance(win_data["windows"], list)

    asyncio.run(_run())


def test_mcp_powershell_launcher_roundtrip() -> None:
    """Verify the exact PowerShell launcher declared in .mcp.json speaks clean stdio JSON-RPC."""
    async def _run() -> None:
        params = StdioServerParameters(
            command="powershell.exe",
            args=[
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "scripts" / "run_mcp.ps1"),
            ],
            cwd=str(ROOT),
            env={"PYTHONUTF8": "1", "SKYDIVE_PLUGIN_ROOT": str(ROOT)},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_res = await session.list_tools()
                assert len(tools_res.tools) >= 10

    asyncio.run(_run())
