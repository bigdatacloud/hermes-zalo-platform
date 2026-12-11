#!/usr/bin/env python3
"""Behavior tests for the generic pre-LLM ingress policy."""
from __future__ import annotations

import _modules
import json
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = _modules.load("ingress_policy")
IngressPolicy = MODULE.IngressPolicy
PolicyError = MODULE.PolicyError


def event(**overrides):
    base = {
        "chat_id": "group-1",
        "chat_type": "group",
        "sender_id": "user-1",
        "text": "status update",
        "was_mentioned": False,
        "implicit_mention": False,
        "reply_to_self": False,
        "has_media": False,
    }
    base.update(overrides)
    return base


def test_default_is_backward_compatible_auto():
    policy = IngressPolicy.default()
    ambient = policy.decide(event())
    assert ambient.action == "process_silent"
    assert ambient.call_llm is True
    assert ambient.reply_allowed is False

    directed = policy.decide(event(was_mentioned=True))
    assert directed.action == "process_reply"
    assert directed.call_llm is True
    assert directed.reply_allowed is True

    direct = policy.decide(event(chat_type="dm"))
    assert direct.action == "process_reply"


def test_rules_can_skip_llm_before_agent_dispatch():
    policy = IngressPolicy.from_dict(
        {
            "version": 1,
            "default_action": "skip",
            "rules": [
                {
                    "name": "never-send-media-to-model",
                    "when": {"has_media": True},
                    "action": "skip",
                },
                {
                    "name": "directed-text",
                    "when": {"directed": True, "has_media": False},
                    "action": "process_reply",
                },
            ],
        }
    )
    media = policy.decide(event(was_mentioned=True, has_media=True))
    assert media.action == "skip"
    assert media.call_llm is False
    assert media.rule_name == "never-send-media-to-model"

    directed = policy.decide(event(was_mentioned=True))
    assert directed.action == "process_reply"
    assert directed.rule_name == "directed-text"

    ambient = policy.decide(event())
    assert ambient.action == "skip"
    assert ambient.call_llm is False
    assert ambient.rule_name is None


def test_rules_are_first_match_and_support_exact_scoping_and_regex():
    policy = IngressPolicy.from_dict(
        {
            "version": 1,
            "default_action": "skip",
            "rules": [
                {
                    "name": "blocked-sender",
                    "when": {"sender_ids": ["blocked"]},
                    "action": "skip",
                },
                {
                    "name": "incident-keyword",
                    "when": {
                        "chat_ids": ["group-1"],
                        "chat_types": ["group"],
                        "text_regex": "(?i)incident|outage",
                        "has_text": True,
                    },
                    "action": "process_silent",
                },
            ],
        }
    )
    blocked = policy.decide(event(sender_id="blocked", text="incident"))
    assert blocked.rule_name == "blocked-sender"
    assert blocked.call_llm is False

    incident = policy.decide(event(text="Production OUTAGE"))
    assert incident.rule_name == "incident-keyword"
    assert incident.action == "process_silent"
    assert incident.reply_allowed is False

    other = policy.decide(event(chat_id="group-2", text="incident"))
    assert other.action == "skip"


def test_policy_file_and_validation_fail_closed():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "policy.json"
        path.write_text(
            json.dumps({"version": 1, "default_action": "skip", "rules": []}),
            encoding="utf-8",
        )
        assert IngressPolicy.from_path(path).decide(event()).call_llm is False

    invalid_documents = [
        {"version": 2, "default_action": "skip", "rules": []},
        {"version": 1, "default_action": "send_everything", "rules": []},
        {
            "version": 1,
            "default_action": "skip",
            "rules": [{"name": "bad", "when": {"unknown": True}, "action": "skip"}],
        },
        {
            "version": 1,
            "default_action": "skip",
            "rules": [{"name": "bad-regex", "when": {"text_regex": "("}, "action": "skip"}],
        },
    ]
    for document in invalid_documents:
        try:
            IngressPolicy.from_dict(document)
        except PolicyError:
            pass
        else:
            raise AssertionError(f"invalid policy was accepted: {document}")


def test_deployed_policy_allows_tro_ly_hr_ambient_replies_only_in_hr_groups():
    policy = IngressPolicy.from_path(ROOT / "tests" / "fixtures" / "chinh-sach.mau.json")

    for chat_id in ("8000000000000000338", "8000000000000000341"):
        decision = policy.decide(event(chat_id=chat_id))
        assert decision.action == "process_reply"
        assert decision.call_llm is True
        assert decision.reply_allowed is True
        assert decision.rule_name == "tro-ly-bay-ambient-reply"

    ambient = policy.decide(event(chat_id="8000000000000000308"))
    assert ambient.action == "skip"
    assert ambient.call_llm is False
    assert ambient.reply_allowed is False

    unrelated_ambient = policy.decide(event(chat_id="unrelated-group"))
    assert unrelated_ambient.action == "process_silent"
    assert unrelated_ambient.call_llm is True
    assert unrelated_ambient.reply_allowed is False


def test_message_kinds_predicate_matches_only_listed_kinds():
    """Luật theo LOẠI tin: ảnh bỏ qua, tệp / thoại / chữ đi tiếp — has_media không tách được ba loại này."""
    policy = IngressPolicy.from_dict(
        {
            "version": 1,
            "default_action": "auto",
            "rules": [
                {"name": "bo-anh", "when": {"chat_ids": ["group-1"], "message_kinds": ["image"]}, "action": "skip"},
                {"name": "chu", "when": {"chat_ids": ["group-1"], "has_text": True}, "action": "process_reply"},
            ],
        }
    )
    for overrides in ({"text": "", "has_media": True}, {"text": "lô 12", "has_media": True}, {"text": "@trợ lý xem", "was_mentioned": True}):
        decision = policy.decide(event(message_kind="image", **overrides))
        assert decision.action == "skip" and decision.rule_name == "bo-anh", (overrides, decision)
        assert decision.call_llm is False
    for kind in ("file", "voice", "text", "video"):
        assert policy.decide(event(message_kind=kind, has_media=kind != "text")).rule_name == "chu", kind
    # bên gọi cũ / công cụ chẩn đoán không truyền loại tin → không khớp luật loại tin (hành vi như trước khi có predicate)
    assert policy.decide(event(has_media=True)).rule_name == "chu"
    assert policy.decide(event(message_kind="la-qua", has_media=True)).rule_name == "chu"
    assert policy.decide(event(chat_id="group-2", message_kind="image", has_media=True)).action == "process_silent"


def test_message_kinds_validation_fails_closed():
    for bad in (["anh"], [], "image", ["image", 1]):
        try:
            IngressPolicy.from_dict(
                {"version": 1, "rules": [{"name": "x", "when": {"message_kinds": bad}, "action": "skip"}]}
            )
        except PolicyError:
            continue
        raise AssertionError(f"message_kinds={bad!r} phải bị từ chối")
    assert MODULE.MESSAGE_KINDS == frozenset({"text", "image", "file", "video", "voice", "sticker", "card", "link", "other"})


def test_strip_media_rule_field():
    """strip_media (0.11.0): lượt chạy trên PHẦN CHỮ, tệp đính kèm không tới mô hình — chỉ với process_* / auto."""
    policy = IngressPolicy.from_dict(
        {
            "version": 1,
            "default_action": "auto",
            "rules": [
                {"name": "anh-goi", "action": "process_reply", "strip_media": True,
                 "when": {"chat_ids": ["group-1"], "message_kinds": ["image", "video"], "directed": True, "has_text": True}},
                {"name": "anh", "action": "skip", "when": {"chat_ids": ["group-1"], "message_kinds": ["image", "video"]}},
                {"name": "im", "action": "auto", "strip_media": True, "when": {"chat_ids": ["group-2"]}},
            ],
        }
    )
    for kind in ("image", "video"):
        d = policy.decide(event(message_kind=kind, has_media=True, text="@trợ lý xem", was_mentioned=True))
        assert d.rule_name == "anh-goi" and d.action == "process_reply" and d.call_llm and d.strip_media is True, (kind, d)
        d = policy.decide(event(message_kind=kind, has_media=True, text="lô 12"))
        assert d.rule_name == "anh" and d.call_llm is False and d.strip_media is False, (kind, d)
    d = policy.decide(event(chat_id="group-2", has_media=True, text="x"))
    assert d.action == "process_silent" and d.strip_media is True, d
    assert policy.decide(event(chat_id="group-3", text="x")).strip_media is False   # mặc định: không bỏ gì
    for bad in ({"action": "skip", "strip_media": True}, {"action": "process_reply", "strip_media": "yes"}):
        try:
            IngressPolicy.from_dict({"version": 1, "rules": [dict(bad, name="x", when={"chat_ids": ["g"]})]})
        except PolicyError:
            continue
        raise AssertionError(f"{bad!r} phải bị từ chối")


def main():
    test_strip_media_rule_field()
    test_default_is_backward_compatible_auto()
    test_rules_can_skip_llm_before_agent_dispatch()
    test_rules_are_first_match_and_support_exact_scoping_and_regex()
    test_policy_file_and_validation_fail_closed()
    test_deployed_policy_allows_tro_ly_hr_ambient_replies_only_in_hr_groups()
    test_message_kinds_predicate_matches_only_listed_kinds()
    test_message_kinds_validation_fails_closed()
    print("ingress policy tests passed")


if __name__ == "__main__":
    main()
