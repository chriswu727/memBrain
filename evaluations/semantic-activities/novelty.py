"""Describe lexical overlap in the frozen results without loading the encoder or running inference."""
import hashlib
import re
from collections import Counter

from fit import HERE, rows, training


def paired(row):
    if "turns" in row:
        return list(zip(row["turns"], row["reports"], strict=True))
    return [(row["text"], row["report"])]


def masked(text, report):
    """Mask both arguments, preserve the action and context, fold case and ignore punctuation."""
    terms = sorted((re.escape(report[k]) for k in ("purpose", "value")), key=len, reverse=True)
    return re.sub(r"[^\w]+", " ", re.sub("|".join(terms), " _ ", text).casefold()).strip()


def main():
    seen = [(t, r) for t, r, _ in training()]
    for part in ("heldout", "transfer", "sealed-multi"):
        for row in rows(f"../activity-review/{part}.json"):
            seen.extend(paired(row))
    corpus = "\n".join(t.casefold() for t, _ in seen)
    actions = {r["action"].casefold() for _, r in seen if r}
    contexts = {masked(t, r) for t, r in seen if r}
    results = rows("blind-result.json")
    counts = {name: Counter() for name in ("unseen arguments", "unseen masked text", "both", "unseen action")}
    for name, grades in results["cases"].items():
        if hashlib.sha256((HERE / name).read_bytes()).hexdigest() != results["input_sha256"][name]:
            raise ValueError("Evaluation inputs changed")
        for row, grade in zip(rows(name), grades, strict=True):
            if row["id"] != grade["id"]:
                raise ValueError("Unexpected case order")
            for (text, report), off, on in zip(paired(row), grade["baseline"]["scores"],
                                               grade["semantic"]["scores"], strict=True):
                if not report:
                    continue
                new_args = all(report[k].casefold() not in corpus for k in ("purpose", "value"))
                new_text = masked(text, report) not in contexts
                new_action = report["action"].casefold() not in actions
                for count, selected in zip(counts.values(), (new_args, new_text, new_args and new_text, new_action),
                                           strict=True):
                    if selected:
                        count.update(total=1, off=off == "exact", on=on == "exact")
    for group, count in counts.items():
        print(group, dict(count))


if __name__ == "__main__":
    main()
