"""Declarative pre-LLM ingress policy for messaging adapters.

The policy runs before ``BasePlatformAdapter.handle_message``.  It can prevent
ambient traffic or media from reaching a model at all, while preserving the
existing process-silently behavior as the backward-compatible default.

Standard library only: the module is imported by path from outside the plugin (ops scripts), so it must not pull in
``core`` or any other sibling. Resolving the legacy file name is therefore the caller's job (``core.adapter._configured_ingress_policy_path``),
using the two file names below; ``IngressPolicy.from_path`` reads exactly the path it is given.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Pattern

# Policy file names. The new name is what a deployment is configured with (CHAT_BRIDGE_INGRESS_POLICY_FILE); the legacy name may still be on disk — a configured path ending in FILE_NAME falls back to the legacy file beside it.
FILE_NAME = "ingress-policy.json"
LEGACY_FILE_NAME = "pre-llm-policy.json"

ACTIONS = {"auto", "skip", "process_silent", "process_reply"}
PREDICATES = {
    "chat_ids",
    "chat_types",
    "sender_ids",
    "directed",
    "was_mentioned",
    "implicit_mention",
    "reply_to_self",
    "has_media",
    "has_text",
    "text_regex",
    "message_kinds",
}
DIRECT_CHAT_TYPES = {"dm", "direct", "user"}
# Loại tin: bên gọi (adapter) phân loại tin theo kiểu tin của nền tảng
# rồi truyền ``message_kind``; lõi chỉ biết bộ từ vựng chung này. Giá trị lạ trong luật = lỗi nạp (gõ sai sẽ không bao giờ khớp → ảnh lọt
# âm thầm). Sự kiện thiếu / lạ ``message_kind`` (bên gọi cũ, test, công cụ chẩn đoán) KHÔNG khớp luật ``message_kinds`` nào.
MESSAGE_KINDS = frozenset({"text", "image", "file", "video", "voice", "sticker", "card", "link", "other"})
LIST_PREDICATES = {"chat_ids", "chat_types", "sender_ids", "message_kinds"}


class PolicyError(ValueError):
    """Raised when a configured policy cannot be validated safely."""


class Decision(NamedTuple):
    action: str
    call_llm: bool
    reply_allowed: bool
    rule_name: Optional[str]
    # Thả cảm xúc: process_reply luôn được; process_silent chỉ khi luật ghi "react_allowed": true (lượt im — không chữ,
    # chỉ cảm xúc, vd 👍 lên tin giao việc tag người khác); skip không có lượt nào.
    react_allowed: bool = False
    # Cách trả lời trong nhóm, chỉ áp ở lượt
    # được nói: reply_quote = câu trả lời TRÍCH tin đang trả lời; reply_tag = "sender" (tag người gửi) | "related" (người gửi + người
    # được tag trong tin) | "none".
    reply_quote: bool = False
    reply_tag: str = "none"
    # strip_media: lượt chạy trên PHẦN CHỮ của tin; bên gọi bỏ mọi tệp đính kèm
    # (ảnh, video, tệp, thoại) trước mô hình. Lõi chỉ mang cờ — cách bỏ là việc của adapter từng nền tảng. Trường cuối, có mặc định:
    # bên gọi cũ / bộ giả trong test không có trường này vẫn chạy (adapter đọc bằng getattr).
    strip_media: bool = False


class _Rule(NamedTuple):
    name: str
    when: Mapping[str, Any]
    action: str
    text_pattern: Optional[Pattern[str]]
    react_allowed: bool = False
    reply_quote: bool = False
    reply_tag: str = "none"
    strip_media: bool = False


def _string_list(value: Any, field: str) -> frozenset[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise PolicyError(f"{field} must be an array of strings")
    return frozenset(value)


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise PolicyError(f"{field} must be boolean")
    return value


REPLY_TAGS = {"none", "sender", "related"}


def _decision(action: str, event: Mapping[str, Any], rule_name: Optional[str], react_allowed: bool = False,
              reply_quote: bool = False, reply_tag: str = "none", strip_media: bool = False) -> Decision:
    if action == "auto":
        directed = bool(event.get("directed"))
        action = "process_reply" if directed else "process_silent"
    if action == "skip":
        return Decision(action, False, False, rule_name)
    if action == "process_silent":
        return Decision(action, True, False, rule_name, react_allowed, strip_media=strip_media)
    if action == "process_reply":
        return Decision(action, True, True, rule_name, True, reply_quote, reply_tag, strip_media)
    raise PolicyError(f"unsupported action: {action}")


class IngressPolicy:
    """Validated first-match-wins policy for deciding whether to call an LLM."""

    def __init__(self, default_action: str, rules: List[_Rule]) -> None:
        self.default_action = default_action
        self.rules = tuple(rules)

    @classmethod
    def default(cls) -> "IngressPolicy":
        return cls.from_dict({"version": 1, "default_action": "auto", "rules": []})

    @classmethod
    def from_path(cls, path: str | Path) -> "IngressPolicy":
        source = Path(path)
        try:
            document = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PolicyError(f"cannot load ingress policy {source}: {exc}") from exc
        return cls.from_dict(document)

    @classmethod
    def from_dict(cls, document: Any) -> "IngressPolicy":
        if not isinstance(document, dict):
            raise PolicyError("policy must be a JSON object")
        unknown_top = set(document).difference({"version", "default_action", "rules"})
        if unknown_top:
            raise PolicyError(f"unknown top-level fields: {sorted(unknown_top)}")
        if document.get("version") != 1:
            raise PolicyError("policy version must be 1")
        default_action = document.get("default_action", "auto")
        if default_action not in ACTIONS:
            raise PolicyError(f"invalid default_action: {default_action}")
        raw_rules = document.get("rules", [])
        if not isinstance(raw_rules, list):
            raise PolicyError("rules must be an array")

        rules: List[_Rule] = []
        names: set[str] = set()
        for index, raw_rule in enumerate(raw_rules):
            if not isinstance(raw_rule, dict):
                raise PolicyError(f"rule {index} must be an object")
            unknown_rule = set(raw_rule).difference({"name", "when", "action", "react_allowed", "reply_quote", "reply_tag", "strip_media"})
            if unknown_rule:
                raise PolicyError(f"rule {index} has unknown fields: {sorted(unknown_rule)}")
            name = raw_rule.get("name")
            if not isinstance(name, str) or not name.strip():
                raise PolicyError(f"rule {index} requires a non-empty name")
            if name in names:
                raise PolicyError(f"duplicate rule name: {name}")
            names.add(name)
            action = raw_rule.get("action")
            if action not in ACTIONS:
                raise PolicyError(f"rule {name} has invalid action: {action}")
            raw_when = raw_rule.get("when")
            if not isinstance(raw_when, dict) or not raw_when:
                raise PolicyError(f"rule {name} requires a non-empty when object")
            unknown_predicates = set(raw_when).difference(PREDICATES)
            if unknown_predicates:
                raise PolicyError(
                    f"rule {name} has unknown predicates: {sorted(unknown_predicates)}"
                )

            when: Dict[str, Any] = {}
            pattern: Optional[Pattern[str]] = None
            for field, value in raw_when.items():
                if field in LIST_PREDICATES:
                    when[field] = _string_list(value, f"rule {name}.{field}")
                    if field == "message_kinds":
                        unknown_kinds = when[field].difference(MESSAGE_KINDS)
                        if unknown_kinds or not when[field]:
                            raise PolicyError(
                                f"rule {name}.message_kinds must be a non-empty subset of {sorted(MESSAGE_KINDS)}"
                                + (f" (unknown: {sorted(unknown_kinds)})" if unknown_kinds else "")
                            )
                elif field == "text_regex":
                    if not isinstance(value, str) or not value:
                        raise PolicyError(f"rule {name}.text_regex must be a non-empty string")
                    try:
                        pattern = re.compile(value)
                    except re.error as exc:
                        raise PolicyError(f"rule {name}.text_regex is invalid: {exc}") from exc
                else:
                    when[field] = _boolean(value, f"rule {name}.{field}")
            react_allowed = _boolean(raw_rule.get("react_allowed", False), f"rule {name}.react_allowed")
            if react_allowed and action not in {"process_silent", "auto"}:
                raise PolicyError(f"rule {name}.react_allowed only applies to process_silent / auto (process_reply always may react)")
            reply_quote = _boolean(raw_rule.get("reply_quote", False), f"rule {name}.reply_quote")
            reply_tag = raw_rule.get("reply_tag", "none")
            if reply_tag not in REPLY_TAGS:
                raise PolicyError(f"rule {name}.reply_tag must be one of {sorted(REPLY_TAGS)}")
            if (reply_quote or reply_tag != "none") and action == "skip":
                raise PolicyError(f"rule {name}.reply_quote / reply_tag do not apply to skip (no turn runs)")
            strip_media = _boolean(raw_rule.get("strip_media", False), f"rule {name}.strip_media")
            if strip_media and action == "skip":
                raise PolicyError(f"rule {name}.strip_media does not apply to skip (no turn runs)")
            rules.append(_Rule(name.strip(), when, action, pattern, react_allowed, reply_quote, reply_tag, strip_media))
        return cls(default_action, rules)

    def decide(self, raw_event: Mapping[str, Any]) -> Decision:
        event = dict(raw_event)
        chat_type = str(event.get("chat_type", "")).lower()
        event["chat_type"] = chat_type
        event["chat_id"] = str(event.get("chat_id", ""))
        event["sender_id"] = str(event.get("sender_id", ""))
        event["text"] = str(event.get("text", ""))
        # has_text: bên gọi biết chữ GỐC của người gửi (adapter bỏ URL ảnh / file, sticker); không có thì suy từ text
        if raw_event.get("has_text") is None:
            event["has_text"] = bool(event["text"].strip())
        else:
            event["has_text"] = bool(raw_event.get("has_text"))
        event["has_media"] = bool(event.get("has_media"))
        event["message_kind"] = str(event.get("message_kind") or "")
        event["directed"] = bool(
            chat_type in DIRECT_CHAT_TYPES
            or event.get("was_mentioned")
            or event.get("implicit_mention")
            or event.get("reply_to_self")
        )

        for rule in self.rules:
            if self._matches(rule, event):
                return _decision(rule.action, event, rule.name, rule.react_allowed, rule.reply_quote, rule.reply_tag, rule.strip_media)
        return _decision(self.default_action, event, None)

    @staticmethod
    def _matches(rule: _Rule, event: Mapping[str, Any]) -> bool:
        for field, expected in rule.when.items():
            if field == "chat_ids" and event["chat_id"] not in expected:
                return False
            if field == "chat_types" and event["chat_type"] not in expected:
                return False
            if field == "sender_ids" and event["sender_id"] not in expected:
                return False
            if field == "message_kinds" and event["message_kind"] not in expected:
                return False
            if field not in LIST_PREDICATES:
                if bool(event.get(field)) is not expected:
                    return False
        if rule.text_pattern is not None and not rule.text_pattern.search(event["text"]):
            return False
        return True
