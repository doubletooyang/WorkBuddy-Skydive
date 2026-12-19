"""Unit tests for safety guardrails, stop phrases, confirmation & mode switching."""

from workbuddy_skydive.safety import (
    assess_action_risk,
    is_stop_utterance,
    parse_confirmation_utterance,
    parse_mode_switch_utterance,
)


def test_high_risk_payment_delete_send() -> None:
    r_pay = assess_action_risk("click", target_label="立即支付")
    assert r_pay.requires_confirmation and r_pay.category == "payment"

    r_del = assess_action_risk("click", target_label="永久删除该文件")
    assert r_del.requires_confirmation and r_del.category == "destructive"

    r_send = assess_action_risk("click", target_label="发送")
    assert r_send.requires_confirmation and r_send.category == "send_submit"

    r_msg_enter = assess_action_risk("hotkey", hotkey=["enter"], active_window_title="微信")
    assert r_msg_enter.requires_confirmation and r_msg_enter.category == "send_submit"

    r_shell = assess_action_risk("type_text", text="rm -rf /tmp/demo", active_window_title="Windows PowerShell")
    assert r_shell.requires_confirmation and r_shell.category == "shell_danger"

    r_close = assess_action_risk("hotkey", hotkey=["Alt", "F4"])
    assert r_close.requires_confirmation and r_close.category == "window_close"

    r_normal = assess_action_risk("click", target_label="新建标签页", active_window_title="Microsoft Edge")
    assert not r_normal.requires_confirmation and r_normal.level == "low"


def test_stop_utterances() -> None:
    for s in ("停", "停下！", "别动", "先暂停一下", "stop", "Pause", "我来接管"):
        assert is_stop_utterance(s), f"Expected stop for {s!r}"
    for s in ("帮我打开浏览器查一下天气", "点击右上角的设置图标"):
        assert not is_stop_utterance(s), f"Unexpected stop for {s!r}"


def test_confirmation_parsing() -> None:
    for s in ("确认", "好的", "可以，继续吧", "yes", "confirm"):
        assert parse_confirmation_utterance(s) is True, f"Expected approve for {s!r}"
    for s in ("取消", "不要", "不确认", "别发", "cancel", "no"):
        assert parse_confirmation_utterance(s) is False, f"Expected reject for {s!r}"
    assert parse_confirmation_utterance("今天天气不错") is None


def test_mode_switch_parsing() -> None:
    assert parse_mode_switch_utterance("切换到教学模式") == "guide"
    assert parse_mode_switch_utterance("只画框别帮我点") == "guide"
    assert parse_mode_switch_utterance("切换到代操模式") == "act"
    assert parse_mode_switch_utterance("直接帮我点吧") == "act"
    assert parse_mode_switch_utterance("打开记事本") is None
