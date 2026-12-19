"""Safety guardrails: high-risk action classification, voice stop-phrase & intent detection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RiskAssessment:
    level: Literal["low", "medium", "high"]
    requires_confirmation: bool
    category: str
    reason: str


# High-risk action keywords in UI labels / captions / typed text
_PAYMENT_KEYWORDS = (
    "支付", "付款", "立即支付", "确认支付", "下单", "结算", "转账", "汇款", "打款",
    "充值", "购买", "提交订单", "确认付款", "pay", "checkout", "purchase", "buy now",
    "place order", "transfer", "wire", "confirm payment",
)

_SEND_SUBMIT_KEYWORDS = (
    "发送", "提交", "发布", "发表", "群发", "回复", "推送", "广播", "确认提交",
    "send", "submit", "publish", "post", "reply all", "broadcast", "merge", "deploy",
)

_DELETE_DESTRUCTIVE_KEYWORDS = (
    "删除", "清空", "永久删除", "彻底删除", "卸载", "格式化", "重置", "注销", "销毁",
    "移除", "清理回收站", "delete", "remove", "erase", "wipe", "format", "uninstall",
    "destroy", "purge", "drop table", "rm -rf", "del /", "remove-item",
)

_AUTH_SECURITY_KEYWORDS = (
    "密码", "验证码", "授权", "同意授权", "权限", "管理员", "登录确认", "修改密码",
    "password", "passcode", "otp", "authorize", "grant permission", "sudo", "uac",
)

_DANGEROUS_SHELL_PATTERNS = (
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f\b", re.IGNORECASE),
    re.compile(r"\bremove-item\b.*-recurse", re.IGNORECASE),
    re.compile(r"\bformat\s+[a-z]:", re.IGNORECASE),
    re.compile(r"\bshutdown\b", re.IGNORECASE),
    re.compile(r"\breg\s+delete\b", re.IGNORECASE),
    re.compile(r"\bgit\s+push\s+.*--force", re.IGNORECASE),
)

_MESSAGING_APPS = (
    "微信", "wechat", "企业微信", "钉钉", "dingtalk", "飞书", "feishu", "lark",
    "qq", "tim", "slack", "discord", "telegram", "teams", "outlook", "foxmail",
    "mail", "gmail", "邮件",
)

_TERMINAL_APPS = (
    "powershell", "cmd.exe", "命令提示符", "terminal", "终端", "windows terminal", "git bash",
)

# Voice stop/pause commands (matched on normalized utterance)
_STOP_PHRASES = (
    "停", "停下", "停止", "别动", "别点了", "住手", "暂停", "等一下", "先停", "停一下",
    "我来", "我接管", "交给我就行", "别操作", "取消操作",
    "stop", "halt", "pause", "freeze", "wait", "hands off", "take over",
)

_APPROVE_PHRASES = (
    "确认", "确定", "好的", "好", "可以", "行", "继续", "执行", "通过", "同意", "点吧", "发吧",
    "yes", "confirm", "approve", "ok", "okay", "proceed", "go ahead", "do it",
)

_REJECT_PHRASES = (
    "取消", "不要", "别发", "别删", "别点", "算了", "拒绝", "不行", "不同意", "不确认",
    "no", "cancel", "reject", "abort", "deny", "don't", "nope",
)

_GUIDE_MODE_PHRASES = (
    "教学模式", "引导模式", "只画框", "别帮我点", "教我点", "你指给我看", "只标注",
    "guide mode", "teaching mode", "annotate only",
)

_ACT_MODE_PHRASES = (
    "代操模式", "自动模式", "自动操作", "帮我点", "直接操作", "自己动手", "切换代操",
    "act mode", "auto mode", "take action",
)


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[\s，。！？,.!?、；;：:\"'`~·]+", " ", (text or "").strip().lower())
    return cleaned.strip()


def is_stop_utterance(text: str) -> bool:
    """Return True if a spoken/typed utterance is an immediate stop/pause command."""
    norm = _normalize(text)
    if not norm:
        return False
    # Exact match or short urgent stop phrase (<= 14 chars containing a stop keyword)
    if norm in _STOP_PHRASES:
        return True
    compact = norm.replace(" ", "")
    if compact in _STOP_PHRASES:
        return True
    if len(compact) <= 10:
        for phrase in _STOP_PHRASES:
            p = phrase.replace(" ", "")
            if len(p) >= 2 and p in compact:
                return True
            if p == "停" and (compact.startswith("停") or compact.endswith("停")):
                return True
    return False


def parse_confirmation_utterance(text: str) -> bool | None:
    """Parse voice/text response to a pending confirmation prompt. Returns True/False/None."""
    norm = _normalize(text)
    if not norm:
        return None
    compact = norm.replace(" ", "")
    # Check reject first so "不确认" / "别发" never matches "确认" / "发"
    for phrase in _REJECT_PHRASES:
        p = phrase.replace(" ", "")
        if compact == p or (len(p) >= 2 and p in compact):
            return False
    for phrase in _APPROVE_PHRASES:
        p = phrase.replace(" ", "")
        if compact == p or (len(p) >= 2 and p in compact):
            return True
    return None


def parse_mode_switch_utterance(text: str) -> Literal["guide", "act"] | None:
    """Detect if the user asked to switch between Guide and Act modes."""
    norm = _normalize(text)
    if not norm:
        return None
    compact = norm.replace(" ", "")
    for phrase in _GUIDE_MODE_PHRASES:
        if phrase.replace(" ", "") in compact:
            return "guide"
    for phrase in _ACT_MODE_PHRASES:
        if phrase.replace(" ", "") in compact:
            return "act"
    return None


def assess_action_risk(
    action_type: str,
    target_label: str = "",
    text: str = "",
    hotkey: list[str] | None = None,
    active_window_title: str = "",
) -> RiskAssessment:
    """Classify whether a desktop action requires explicit user confirmation before execution."""
    combined_target = f"{target_label} {text}".lower()
    win_lower = (active_window_title or "").lower()
    hk_lower = [k.lower() for k in (hotkey or [])]

    # 1. Payment / Financial
    for kw in _PAYMENT_KEYWORDS:
        if kw in combined_target:
            return RiskAssessment(
                level="high",
                requires_confirmation=True,
                category="payment",
                reason=f"涉及支付/下单/财务操作（命中关键词：{kw}）",
            )

    # 2. Dangerous shell command typed or executed in terminal
    for pat in _DANGEROUS_SHELL_PATTERNS:
        if pat.search(text or ""):
            return RiskAssessment(
                level="high",
                requires_confirmation=True,
                category="shell_danger",
                reason="检测到高危系统/终端命令",
            )

    # 3. Destructive / Delete
    for kw in _DELETE_DESTRUCTIVE_KEYWORDS:
        if kw in combined_target:
            return RiskAssessment(
                level="high",
                requires_confirmation=True,
                category="destructive",
                reason=f"涉及删除/清空/卸载等不可逆操作（命中关键词：{kw}）",
            )

    if action_type == "hotkey" and hk_lower in (["shift", "delete"], ["delete", "shift"]):
        return RiskAssessment(
            level="high",
            requires_confirmation=True,
            category="destructive",
            reason="Shift+Delete 将永久删除文件",
        )

    # 4. Security / Auth / Credentials
    for kw in _AUTH_SECURITY_KEYWORDS:
        if kw in combined_target:
            return RiskAssessment(
                level="high",
                requires_confirmation=True,
                category="security",
                reason=f"涉及密码/验证码/权限授权（命中关键词：{kw}）",
            )

    # 5. Send / Submit / Publish (messages, emails, forms)
    for kw in _SEND_SUBMIT_KEYWORDS:
        if kw in (target_label or "").lower():
            return RiskAssessment(
                level="high",
                requires_confirmation=True,
                category="send_submit",
                reason=f"涉及发送消息/提交表单/对外发布（目标：{target_label}）",
            )

    # Pressing Enter / Ctrl+Enter inside messaging apps
    is_messaging = any(app in win_lower for app in _MESSAGING_APPS)
    if is_messaging and action_type in ("hotkey", "key_press"):
        if "enter" in hk_lower or "return" in hk_lower:
            return RiskAssessment(
                level="high",
                requires_confirmation=True,
                category="send_submit",
                reason=f"在通讯软件（{active_window_title}）中按回车可能直接发送消息",
            )

    # Pressing Enter in terminal
    is_terminal = any(app in win_lower for app in _TERMINAL_APPS)
    if is_terminal and action_type == "type_text" and (text.endswith("\n") or text.endswith("\r")):
        return RiskAssessment(
            level="high",
            requires_confirmation=True,
            category="shell_execute",
            reason=f"在终端（{active_window_title}）中即将直接回车执行命令",
        )

    # 6. Closing windows with Alt+F4 is medium/high
    if action_type == "hotkey" and set(hk_lower) == {"alt", "f4"}:
        return RiskAssessment(
            level="high",
            requires_confirmation=True,
            category="window_close",
            reason="Alt+F4 将直接关闭当前窗口（可能有未保存内容）",
        )

    return RiskAssessment(
        level="low",
        requires_confirmation=False,
        category="normal",
        reason="常规桌面交互操作",
    )
