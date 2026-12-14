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


_DAY = r"(?:today|yesterday|this (?:morning|afternoon|evening|week)|last (?:night|week)|on \w+day)"
_ENGLISH = re.compile(
    r"(?:(?:for|during) (?P<front>[^,]+?),? )?I(?:'ve| have)? (?:still |usually |always |again )?"
    r"(?P<action>(?P<stop>(?:stopped|quit) using|no longer use|don't use)|"
    r"(?P<switch>now use|now prefer|(?:switched|changed|moved) (?:back )?(?:from (?P<old>.+?) )?to)|"
    r"use|used|chose|choose|picked|(?P<prefer>prefer)|went with|opted for|worked with|"
    r"ordered|had|ate|drank|wore|bought|took|rode) (?P<rest>.+)", re.I)
_WITH = re.compile(
    r"I (?P<action>made|prepared|cooked|baked|wrote|drew|painted|took|recorded|edited|tracked|"
    r"organized|kept|did|finished|completed|practiced|packed|read|printed|built|worked on) "
    r"(?P<topic>.+?) (?:with|using|in|on) (?P<value>.+)", re.I)
_ARTICLE = re.compile(r"^(?:my|a|an|the|today's|yesterday's|this week's) ", re.I)
_PHRASE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9+#-]*(?: [a-zA-Z0-9][a-zA-Z0-9+#-]*){0,5}")
_UNSAFE = re.compile(
    r"\b(?:if|when|unless|only|except|sometimes|once|just|instead|rather|perhaps|maybe|probably|possibly|"
    r"would|could|might|should|can|will|may|tomorrow|later|next|never|no|not|without|but|however|"
    r"also|and|or|then|as|until|before|after|while|because|that|than|to|from|for|"
    r"I|we|he|she|they|you|it|them|this|these|those|something|anything|nothing|"
    r"plan|planning|testing|trying|hope|wish|think|guess|want|please|example|pretend|suppose|"
    r"used|use|switched|stopped|trial|temporarily|again|same|said|remember|remembered|joke|formerly|previously|apparently)\b", re.I)


def argument_text(quote: str) -> str:
    """Use the same argument boundary for a host's full noun phrase and the literal reader."""
    return _ARTICLE.sub("", quote)


def _english(body, *, keep_verb=False, review=False):
    original = body.replace("\u2019", "'")
    body = re.sub(rf"^{_DAY},? | {_DAY}$", "", original, flags=re.I)
    body = re.sub(r" again$", "", body, flags=re.I)
    old, mode, preference = "", "use", False
    if match := _WITH.fullmatch(body):
        value, topic = match["value"], match["topic"]
    elif match := _ENGLISH.fullmatch(body):
        old = match["old"] or ""
        mode = "stop" if match["stop"] else "switch" if match["switch"] else "use"
        preference = bool(match["prefer"] or (match["switch"] or "").lower() == "now prefer")
        rest = match["rest"]
        if mode != "use":
            if re.search(r"\b(?:yesterday|last|on \w+day)\b", original, re.I):
                return None
            if (match["stop"] or "").lower() == "don't use" and not rest.lower().endswith(" anymore"):
                return None
            rest = re.sub(r" (?:anymore|altogether|from now on)$", "", rest, flags=re.I)
        if match["front"]:
            value, topic = rest, match["front"]
        else:
            parts = re.split(r" (?:for|to|during|on) ", rest, maxsplit=1, flags=re.I)
            if len(parts) != 2:
                return None
            value, topic = parts
            if not keep_verb:
                topic = re.sub(r"^(?:make|prepare|write|record|track|do|take|cook|bake|create) ", "", topic, flags=re.I)
    else:
        return None
    value, topic, old = (argument_text(part) for part in (value, topic, old))
    # A host can judge a free-form purpose in context. Keep the literal reader
    # and the choice itself conservative, even when proposing a draft.
    parts = [value] + ([old] if old else []) + ([] if review else [topic])
    if old == value or any(not _PHRASE.fullmatch(part) or _UNSAFE.search(part) for part in parts):
        return None
    return Choice(topic, value, mode, old, preference), match["action"]


_ZH_DAY = r"(?:今天|昨天|前天|上周|这周|今早|昨晚|早上|上午|下午|晚上|这次|上次|周[一二三四五六日末])"
_ZH_PART = re.compile(r"[a-zA-Z0-9\u3400-\u9fff][a-zA-Z0-9+#\u3400-\u9fff-]{0,31}")
_ZH_UNSAFE = re.compile(
    r"我|他|她|你|它|如果|假如|可能|或|但|和|也|只|还|就|先|不|没|别|除|暂|试|打算|计划|"
    r"明天|以后|下次|想|希望|应该|也许|大概|偶尔|觉得|吗|呢|吧|然后|否则|而|再|据说|来|"
    r"曾经|以前|当时|说过|还是|又|改用|停用|换成|同一次|一次|开玩笑|翻译|假设|请|将会|下周|听说|别人|避|拒绝|讨厌|放弃")
# Match the entire transition before a shorter use verb in either word order.
# Otherwise the start of a compound predicate can become part of the topic.
_ZH_TRANSITION = (
    r"(?P<stop>不再(?:使用|用|选|坐|喝|吃|买)|停止使用|停用|彻底不用)|"
    r"(?P<switch>(?:现在|已经)?(?:改用|换成|改成|改坐|改喝|改吃|改选)|现在(?:使用|用)|从(?P<old>.+?)改用)")
_CHINESE = re.compile(
    r"(?P<front>[\u3400-\u9fffA-Za-z0-9]{0,24}?)[，, ]?我(?:已经|平时|通常|一直|还是|又|也|都)?"
    rf"(?P<action>{_ZH_TRANSITION}"
    r"|选择用|使用|用|选择|选|坐|骑|搭|点|喝|吃|买|穿)了? *(?P<rest>.+)")
_SUFFIX = re.compile(
    r"我(?:还是|又|也)?(?P<topic>[\u3400-\u9fffA-Za-z0-9]{2,24}?)[，, ]?"
    rf"(?:还是|又|也|都)?(?:{_ZH_TRANSITION}|用|选|坐|点)(?:了|的是|的还是)? *(?P<value>.+)")
# Require an explicit connector, a script boundary, a verb followed by 了 or
# a distinct compound verb. Do not segment arbitrary adjacent Chinese nouns.
_INSTRUMENT = re.compile(
    r"(?P<value>.+?)(?P<action>(?:写|记|画|做|拍|煮|泡|练|装|带|读|去|看)了|"
    r"(?:记录|整理|练习|打印|处理|制作|修理|编辑|管理|准备|保存|描绘|绘制|复习|学习|计算|清洗|拍摄|收听|阅读)了?)"
    r"(?P<object>.+)")


def _chinese(body, *, review=False):
    original = body
    body = re.sub(rf"^(我?){_ZH_DAY}[，, ]?", r"\1", body)
    if re.search("以后|今后|将来|未来|明天|下周|打算|计划|以为|认为|猜测|说我|觉得", body):
        return None
    body = re.sub(r"^(?:从今天起|从现在起|从这周起|现在)[，, ]?", "", body)
    match = _CHINESE.fullmatch(body) or _SUFFIX.fullmatch(body)
    if not match:
        return None
    mode = "stop" if match["stop"] else "switch" if match["switch"] else "use"
    if mode != "use" and re.search("昨天|前天|上周|昨晚|上次", original):
        return None
    old = match["old"] or ""
    if match.re is _CHINESE:
        rest = re.sub(r"^的(?:还是|是)", "", match["rest"]).removesuffix("了")
        if match["front"]:
            value, topic = rest, match["front"]
        elif "来" in rest:
            value, topic = rest.split("来", 1)
        elif split := _INSTRUMENT.fullmatch(rest):
            value, topic = split["value"], split["action"].removesuffix("了") + split["object"]
        elif split := re.fullmatch(r"([A-Za-z][A-Za-z0-9+#-]*) *([\u3400-\u9fff].+)", rest):
            value, topic = split.groups()
        else:
            return None
    else:
        topic, value = match["topic"], match["value"].removesuffix("了")
    value, topic = value.strip(), topic.strip()
    parts = [value] + ([old] if old else []) + ([] if review else [topic])
    if old == value or any(not _ZH_PART.fullmatch(part) or _ZH_UNSAFE.search(part) for part in parts):
        return None
    # In the suffix form the free text after 我 can name another person or an intention.
    return Choice(topic, value, mode, old), match["action"] if match.re is _CHINESE else None


def _parse(text: str, *, keep_verb=False, review=False) -> tuple[Choice, str | None] | None:
    if not 1 <= len(text) <= 180 or "\n" in text or "\r" in text:
        return None
    body = " ".join(text.split())
    if body.endswith((".", "。")):
        body = body[:-1]
    if re.search(r"[\u3400-\u9fff]", body):
        return _chinese(body, review=review)
    return _english(body, keep_verb=keep_verb, review=review)


def choice(text: str) -> Choice | None:
    parsed = _parse(text)
    return parsed[0] if parsed else None


def report_spans(text: str, proposal: dict) -> dict | None:
    """Unicode code point offsets in the original. Neither guess nor take a partial token."""
    spans = {}
    for name in ("purpose", "value", "action"):
        quote = proposal.get(name)
        if (not isinstance(quote, str) or not 1 <= len(quote) <= 60 or quote != quote.strip()
                or not any(c.isalnum() for c in quote)):
            return None
        start = -1
        while (start := text.find(quote, start + 1)) >= 0:
            stop = start + len(quote)
            if any(0 < i < len(text) and all(c.isascii() and c.isalnum() for c in text[i - 1:i + 1])
                   for i in (start, stop)):
                continue
            # An action inside a quoted argument cannot also be the predicate.
            # Keep repeated arguments ambiguous, even if one contains the other.
            if name == "action" and any(left <= start and stop <= right for left, right in spans.values()):
                continue
            if name in spans or any(start < right and stop > left for left, right in spans.values()):
                return None
            spans[name] = [start, stop]
        if name not in spans:
            return None
    return spans


# A speaker before the pronoun can be giving advice or reporting a request.
# The literal reader for old sourced notes has its own compatibility contract.
_ATTRIBUTION = re.compile(r"(?:建议|推荐|要求|劝|让|叫|提醒|询问|问|请|告诉|指示|希望|鼓励|命令|教|允许|催|逼)[，, ]?我")
_WHEN = re.compile(r"(?:(?:上个?|下个?|这|本|去|明)?(?:周|月|星期|季度|年)|[上下]午|[早晚]上|昨天|今天|明天)")


def attributed_request(text: str) -> bool:
    return bool(_ATTRIBUTION.search(text))


def report(text: str) -> dict | None:
    """Literal reading for an unannotated cue. Never use a draft as an automatic report."""
    return _report(text, review=False)


def _report(text: str, *, review: bool) -> dict | None:
    if not isinstance(text, str) or len(text) > 180 or text != " ".join(text.split()):
        return None
    if not (parsed := _parse(text, keep_verb=True, review=review)):
        return None
    selected, action = parsed
    if attributed_request(text) or _WHEN.fullmatch(selected.topic):
        return None
    # A choice, purchase or possession alone need not mean the user actually used it.
    if selected.preference or not action or action.casefold() in (
            "chose", "choose", "picked", "went with", "opted for", "ordered", "had", "bought", "took",
            "选择用", "选择", "选", "点", "买", "不再选", "不再买", "改选", "现在改选", "已经改选"):
        return None
    if selected.mode == "switch" and action.casefold().startswith("moved "):
        return None  # Also describes relocation.
    if "'" in action:
        # English matching normalizes curly apostrophes without changing code point offsets.
        start = text.replace("’", "'").find(action)
        action = text[start:start + len(action)]
    proposal = {"purpose": selected.topic, "action": action, "value": selected.value, "mode": selected.mode}
    return proposal if report_spans(text, proposal) else None


def review_candidate(text: str) -> dict | None:
    """A single possible reading, for a host that can check the entire message.

    The free-form purpose can include qualifying or even contradictory language.
    It is never sufficient evidence on its own.
    """
    from .cognition import classify_segments

    if report(text):
        return None
    candidate, context = None, []
    for part in classify_segments({"media_type": "text/plain", "text": text}):
        if part["act"] != "direct_statement" or "span" not in part:
            return None
        span = part["span"]
        sentence = text[span["start"]:span["end"]]
        if draft := _report(sentence, review=True):
            if candidate:
                return None
            candidate = draft
        elif choice(sentence):
            return None  # Do not select one of several choices.
        else:
            context.append(sentence.casefold())
    if candidate and any(candidate["purpose"].casefold() in other for other in context):
        return None
    return candidate
