"""Read explicit first-person choices. Do not infer a purpose or resolve synonyms."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Choice:
    topic: str
    value: str
    mode: str
    previous: str = ""
    preference: bool = False


_DAY = r"(?:today|yesterday|this (?:morning|evening|week)|last (?:night|week))"
_ENGLISH = re.compile(
    r"(?:for (?P<front>[^,]+),? )?I "
    r"(?:(?P<stop>stopped using|no longer use)|"
    r"(?P<switch>now use|now prefer|switched (?:from (?P<old>.+?) )?to)|"
    r"use|used|chose|picked|(?P<prefer>prefer)|went with) (?P<rest>.+)", re.I)
_PHRASE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9+#-]*(?: [a-zA-Z0-9][a-zA-Z0-9+#-]*){0,5}")
_UNSAFE = re.compile(
    r"\b(?:if|when|unless|only|except|sometimes|once|just|instead|rather|perhaps|maybe|probably|possibly|"
    r"would|could|might|should|can|will|may|tomorrow|later|next|never|no|not|without|but|however|"
    r"also|and|or|then|as|until|before|after|while|because|that|than|to|from|for|"
    r"I|we|he|she|they|you|it|them|this|these|those|something|anything|nothing|"
    r"plan|planning|testing|trying|hope|wish|think|guess|want|please|example|pretend|suppose)\b", re.I)

_CHINESE = re.compile(
    r"(?:(?:今天|昨天|前天|上周|这周|今早|昨晚)[，, ]*)?我"
    r"(?:今天|昨天|前天|上周|这周|今早|昨晚)?"
    r"(?:(?P<stop>不再用|停止使用)|(?P<switch>(?:现在|已经)?(?:改用|换成)|现在(?:使用|用)|从(?P<old>.+?)改用)"
    r"|选择用|使用|用|选择|选)了? *(?P<rest>.+)")
_HAN = r"[\u3400-\u9fff]"
_ZH_PART = re.compile(r"[a-zA-Z0-9\u3400-\u9fff][a-zA-Z0-9+#\u3400-\u9fff-]{0,31}")
_ZH_UNSAFE = re.compile(
    r"我|他|她|你|它|如果|假如|可能|或|但|和|也|只|还|就|先|不|没|别|除|暂|试|打算|计划|"
    r"明天|以后|下次|想|希望|应该|也许|大概|偶尔|觉得|吗|呢|吧|然后|否则|而|再|据说|来")


def choice(text: str) -> Choice | None:
    if not 1 <= len(text) <= 180 or "\n" in text or "\r" in text:
        return None
    body = " ".join(text.split())
    if body.endswith((".", "。")):
        body = body[:-1]
    if match := _CHINESE.fullmatch(body):
        if (match["stop"] or match["switch"]) and re.search("昨天|前天|上周|昨晚", body):
            return None
        rest = match["rest"].removesuffix("了")
        value, sep, topic = rest.partition("来")
        if not sep:
            # A Latin name followed by a Chinese verb has a visible boundary.
            split = re.fullmatch(r"([A-Za-z][A-Za-z0-9+#-]*) *(%s.+)" % _HAN, rest)
            if not split:
                return None
            value, topic = split.groups()
        value, topic = value.strip(), topic.strip()
        phrase, unsafe = _ZH_PART, _ZH_UNSAFE
    else:
        original = body
        body = re.sub(rf"^{_DAY},? | {_DAY}$", "", body, flags=re.I)
        match = _ENGLISH.fullmatch(body)
        if not match:
            return None
        if (match["stop"] or match["switch"]) and re.search(r"\b(?:yesterday|last)\b", original, re.I):
            return None
        if match["front"]:
            value, topic = match["rest"], match["front"]
        else:
            parts = re.split(" for ", match["rest"], maxsplit=1, flags=re.I)
            if len(parts) != 2:
                return None
            value, topic = parts
        phrase, unsafe = _PHRASE, _UNSAFE
    old = match["old"] or ""
    parts = (value, topic, old) if old else (value, topic)
    if old == value or any(not phrase.fullmatch(part) or unsafe.search(part) for part in parts):
        return None
    mode = "stop" if match["stop"] else "switch" if match["switch"] else "use"
    preference = bool(match.groupdict().get("prefer") or (match["switch"] or "").lower() == "now prefer")
    return Choice(topic, value, mode, old, preference)
