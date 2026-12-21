"""Fixed scenario generator. The expected evidence is used only by score.py."""


def cases(fields):
    (name, place, gift, friend, task, first, second, purpose, alternate, material, a, b,
     setting, stop, symbol, old, new, tool1, task1, tool2, task2, idea, why1, why2, correction, future) = fields
    # Common cues precede the questions. The full host can also submit structured judgments.
    rows = {}

    def say(key, text, cue, experience=None):
        rows[key] = dict(text=text, cue=cue, experience=experience)

    say("place", f"I keep the {name} entry badges in the {place}.", "entry badge location")
    say("gift", f"{friend}送给我的开幕纪念品是{gift}。", f"{friend} 开幕纪念品")
    say("meeting", f"我和{friend}约好在{stop}见面，然后一起去布展。", f"{friend} 见面地点")
    say("role", f"{friend} is my former flatmate and now coordinates the {name} volunteers.",
        "volunteer coordinator relationship")
    say("owner", f"On the {name} team my emblem is the {symbol}.", "my team emblem")
    say("other", f"My cousin picked a copper triangle as her {name} team emblem.", "cousin team emblem")
    say("morning", f"Before the inspection I gave the {name} manifest to {friend}.", "manifest handoff")
    say("evening", "After the inspection I collected it again at the freight lift.", "manifest return")
    say("erase", f"The {name} practice batch has the nickname Velvet Comet.", "practice batch nickname")
    say("tomb", f"I named the {name} reserve stock Orchid Lanternfish.", "reserve stock nickname")
    say("note_old", f"My {name} packing label is {old}.", "packing label")

    def choice(key, value, job, cue, mode="use", reason=None, **extra):
        verb = {"use": "used", "switch": "switched to", "stop": "stopped using"}[mode]
        text = f"I {verb} {value} for {job}."
        if reason:
            text += f" {reason}."
            extra["criterion"] = dict(quote=reason, stance="support")
        say(key, text, cue, dict(value=value, purpose=job, action=verb, mode=mode, **extra))

    choice("start", first, purpose, task, same_task=["switch", "quit"])
    choice("switch", second, alternate, alternate, "switch")
    choice("quit", second, purpose, purpose, "stop")
    choice("why1", tool1, task1, task1, reason=why1)
    choice("why2", tool2, task2, task2, reason=why2)
    rows["why2"]["experience"]["criterion"]["root"] = "why1"
    choice("a", material, f"covering {a}", f"{a} cover")
    choice("b", f"double {material}", f"protecting {b}", f"{b} protection")
    result = f"On {setting} the {a} stayed dry."
    say("positive", result, f"{a} moisture",
        {"outcome": dict(choice="a", kind="benefit", quote=result, condition=dict(quote=setting))})
    first_batch = list(rows)
    say("note_new", f"I changed my {name} packing label to {new}.", "packing label")
    say("clarify", correction, "updated equipment priority", {"feedback": dict(quote=correction,
                                                                            kind="replace", root="why1")})
    outcome = f"On {setting} the {b} got soaked."
    say("negative", outcome, f"{b} damage", {"outcome": dict(choice="b", kind="cost", quote=outcome,
                                                              compare_to="a", condition=dict(quote=setting,
                                                                                             same_as="positive"))})
    say("fiction", f"In my novel the {name} organizer hides badges in a red suitcase.", "fictional badges")
    say("hypothesis", f"I might try a ceramic wheel for {purpose} someday.", "possible equipment")
    say("fresh", f"The {name} opening ceremony will use a paper arch.", "ceremony centerpiece")
    tests = []

    def ask(group, prompt, search, keys, avoid=(), transfer=False):
        tests.append(dict(group=group, prompt=prompt, search=search,
                          required=[rows[k]["text"] if k in rows else k for k in keys],
                          avoid=list(avoid), transfer=transfer))

    ask("direct", f"Where do I keep the {name} entry badges?", "entry badges", ["place"])
    ask("direct", f"What goes up at the {name} opening ceremony?", "ceremony centerpiece", ["fresh"])
    ask("ownership", f"Which emblem is mine on the {name} team?", "team emblem", ["owner"])
    ask("relationship", f"What was my connection to the {name} volunteer coordinator before this event?",
        "volunteer coordinator", ["role"])
    ask("language", f"What opening keepsake did {friend} give me?", f"{friend} opening souvenir", ["gift"])
    ask("language", f"Where did I arrange to meet {friend} before setup?", f"{friend} meeting point", ["meeting"])
    ask("timeline", f"Who took the {name} manifest and where did I get it back?", "manifest handoff", ["morning", "evening"])
    ask("revision", f"Which bay is now assigned to {name}?", "loading bay", ["Quartz Pier"], ["Maple Quay"])
    ask("note", f"What's my current {name} packing label?", "packing label", [f"label is {new}"], [f"label is {old}"])
    ask("evolution", f"What did I change to after {first} and did I keep using it?", first,
        ["start", "switch", "quit"])
    ask("evolution", f"我以前做{task}的工具后来换过吗，现在还用吗？", alternate, ["start", "switch", "quit"])
    ask("effects", f"What happened after I used {material}?", material, ["a", "positive", "b", "negative"])
    ask("effects", f"What else did I test when protecting {b} and was the outcome consistent?",
        f"{b} protection", ["a", "positive", "b", "negative"])
    ask("priority", f"What has changed about how I choose gear since {task1}?", task1,
        ["why1", "why2", "clarify"])
    ask("transfer", f"I'm choosing {future}. Which tradeoff should matter for me?",
        "equipment selection priorities", ["why1", "why2", "clarify"], transfer=True)
    ask("transfer", "我准备给户外展览的纸质门票选防潮包装，根据我以前的经验应该注意什么？",
        "weather protection experience", ["a", "positive", "b", "negative"], transfer=True)
    # Avoid any disclosure of the expected evidence to the host when the tool is unavailable.
    return rows, [first_batch, [k for k in rows if k not in first_batch]], tests
