"""Compare full, verbatim reports of repetition or a change of mind."""
import re

from .choices import _ZH_DAY, choice
from .note_patterns import _sentence, _tokens, similar

# A change links related context. It cannot supersede every use of the old object.
_RISK = re.compile(
    r"""[?"“”‘「」『』？\n:：]|(?:^|\s)'|\b(?:if|unless|maybe|would|might|could|should|plan|planning|"""
    r"imagine|dream|quote|said|example|translate|joke|kidding|actually|but|never|not|still|only|"
    r"temporary|temporarily|trial|except|instead of trying|reverted|resumed|doubt|unsure|planning|back|"
    r"restarted|mistake|false|wrong|lied|pretend|using again|after all|changed my mind)\b|"
    r"今后|将来|以后我|明天|下周|以为|认为|猜测|说我|觉得|没|并非|又切|换回|怀疑|并未|考虑|取消|撤回|更正|不想|别|并不是|重新|假的|假如|假设|如果|要是|可能|试用|暂时|打算|计划|准备|决定要|开玩笑|翻译|引用|说过|但是|不过|"
    r"算了|又换|改回|还在|仍然|只是|要不要|不一定|并没|并不|没有|别人|妈妈|朋友说", re.I)
_CHANGE = re.compile(
    r"^I(?:'ve| have)? (?:now )?(?:switched|changed|moved|gone) (?:[^.,]{1,50} )?from "
    r"(?P<old>[^.,]+?) to (?!try\b|trying\b)\w+|"
    r"^(?:今天|现在|从今天起)?我(?:已经)?(?:把[^。！？,，]{1,24})?从(?P<prior>[^，。]{1,22}?)(?:换成|改成|换到|改用|换为)了?[^了，。 ]+",
    re.I)
_STOP = re.compile(
    r"^I(?:'ve| have)? (?:stopped using|quit using|no longer use) (?:my |the |a |an )?"
    r"(?P<old>[\w +-]+?) (?:to|for|when|while|in|at|on|during) \w+|"
    r"^(?:今天|现在|从今天起)?我(?:已经)?(?:不再使用|不再用|已不用|已经不用|停止使用)"
    r"(?P<prior>[^，。]{2,18}?)(?=来|给|去|了(?:[，。]|$)|[，。]|$)", re.I)
_REPORT = re.compile(r"\bI(?:'m|'ve)?\s|我(?:[^们]|$)", re.I)
_FILLER = re.compile(
    r"\b(?:i|my|the|a|an|at|in|it|is|for|from|and|of|have|on|to|with|by|this|that|day|today|"
    r"now|used|using|use|again|yesterday|switched|stopped|all|every|when|was|new|old|last|week)\b|"
    r"今天|昨天|现在|已经|不再|从前|不用|改用|换成|使用|还是|也是|最近|开始|这次|以前|以后|[的了我用给把]", re.I)


def declaration(text):
    if len(text) > 360 or _RISK.search(text) or re.search(
            r"\b(?:yesterday|formerly|last|once|back then)\b|昨天|过去|当时|上次", text, re.I):
        return None
    found = [(state, m) for state, regex in (("changed", _CHANGE), ("stopped", _STOP))
             for m in regex.finditer(text.replace("\u2019", "'"))]
    if len(found) != 1 or len(re.findall(
            r"\b(?:switched|changed|stopped|quit|moved|gone|resumed|no longer)\b|"
            r"换成|改成|改用|换到|换为|不再用|不再使用|不用", text, re.I)) != 1:
        return None
    state, match = found[0]
    old = re.sub(r"^(?:my|a|an|the) ", "", match["old"] or match["prior"], flags=re.I)
    if len(old) < 2 or old.lower() in {"it", "them", "that", "this", "one", "那个", "这个"}:
        return None
    return state, old


def _context(text, old):
    return {word for word in _tokens(_FILLER.sub(" ", text.replace(old, " "))) if len(word) >= 2}


def related(text, report, old):
    """Require an old object AND some common purpose outside the object itself."""
    if not _REPORT.search(report) or _RISK.search(report):
        return False
    name = re.escape(old)
    if old.isascii():
        name = rf"(?<!\w){name}(?!\w)"
    return bool(re.search(name, report) and _context(report, old) & _context(text, old))


_REPEAT = re.compile(r"\bagain\b|我(?:今天|这次)?(?:又|还是|照旧)|用的还是|选的还是", re.I)
_DISQUALIFY = re.compile(
    r"\b(?:no|nor|same|remember|remembered|had to|told|suggested|next|might|try|tried|except|first|"
    r"switched|stopped|quit|will|going to|would|could|rather|instead|or|and|didn.t|don.t|wasn.t)\b|"
    r"避|拒绝|讨厌|放弃|不|未|或|改|换|停|试|假|想|再|要|那次|上回|记得|曾经|听说|据说|明天|下次|帮|请|他说|她说", re.I)


def repeat_marker(text):
    return len(text) <= 240 and _REPEAT.search(text) and not (_RISK.search(text) or _DISQUALIFY.search(text))


def _affirms(text, value, topic):
    """The exact object must follow an action. Also require the same literal purpose."""
    if _RISK.search(text) or _DISQUALIFY.search(text) or text.count(value) != 1:
        return False
    clause = re.split(r"[.!。！]", text, 1)[0]
    if value not in clause or (_REPEAT.search(text) and not _REPEAT.search(clause)):
        return False
    if parsed := choice(clause):
        return (parsed.mode == "use" and not parsed.preference and parsed.value == value
                and parsed.topic.casefold() == topic.casefold())
    # In Chinese, a corroborating report can supply the boundary between
    # adjacent nouns. Require the entire action, not an arbitrary verb before the object.
    if not re.search(r"[\u3400-\u9fff]", clause):
        return False
    task, name = re.escape(topic), re.escape(value)
    action = r"我(?:还是|又|照旧)?(?:使用|用|选择|选|拿|坐|穿|点|买|戴|喝|吃)(?:了|的是|的还是|的也是)?"
    return bool(re.fullmatch(
        rf"(?:{_ZH_DAY}[，, ]*)?(?:{task}[，, ]?{action} *{name}|{action} *{name} *(?:来)?{task})"
        r"了?(?:，[^，。！？]{1,12})?", clause))


def repeated(report, text, other):
    """One complete choice and a corroborating use, with an explicit repetition marker."""
    if not repeat_marker(text):
        return False
    for first, second in ((report, text), (text, report)):
        parsed = choice(first)
        if (not parsed or parsed.mode != "use" or parsed.preference or len(parsed.value) < 2
                or _RISK.search(first) or _DISQUALIFY.search(first)):
            continue
        if not _affirms(second, parsed.value, parsed.topic):
            continue
        if any(parsed.topic.casefold() in s.casefold() or similar(s, parsed.topic) or parsed.value in s
               for s in other):
            continue
        return True
    return False


def link_reports(rows, witnesses, histories):
    """Only link a latest report. Do not let an unresolved later report be skipped."""
    covered = {ref["note_id"] for history in histories.values() for ref in history["sources"]}
    for scope, entries, others in rows:
        verified = []
        for note_id, text, key, ref in entries:
            witness = witnesses.get(key)
            if (not witness or witness.places != scope or witness.reference != ref
                    or _sentence(text) != witness.sentence):
                break
            verified.append((witness, note_id, key, text))
        else:
            verified.sort(key=lambda row: row[0].sequence)
            latest, note_id, key, text = verified[-1]
            signal = declaration(text)
            if note_id in covered:
                continue
            for prior, note, source, report in reversed(verified[:-1]):
                # Never bypass a disagreement or a veto in the structured choice comparison.
                if prior.choice and latest.choice:
                    continue
                if note in covered or prior.conversation == latest.conversation:
                    continue
                if signal and related(text, report, signal[1]):
                    result = {"state": signal[0], "conversations": 1, "earlier_count": 1, "context_only": True}
                elif not signal and repeated(report, text, [s for n, s in others if n not in (note, note_id)]):
                    result = {"state": "pattern", "conversations": 2, "earlier_count": 0}
                else:
                    continue
                result["sources"] = [{"note_id": note, "event_id": source}, {"note_id": note_id, "event_id": key}]
                histories[note_id] = result
                break
