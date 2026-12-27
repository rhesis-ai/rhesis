"""
A second model that reads finished changelog entries and corrects what it can prove wrong.

It only ever sees entries the tool has just written, so text a person corrected stays as it is.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

from release_tools.breaks import Break, untold
from release_tools.changes import Change
from release_tools.claims import ClaimChecker
from release_tools.entries import (
    PARALLEL_CALLS,
    SECTIONS,
    Entry,
    GenerationFailed,
    ask,
    confirm_drop,
)

# Not the model that writes the entries, so the two don't share their blind spots.
# Of three tried on entries with planted mistakes, it corrected the most and damaged the least.
REVIEWER_MODEL = "gemini-3.8-flash"

# What goes wrong in generated notes. Asked by name: told to "find mistakes", a model finds style.
PROBLEMS = {
    "invented": "It describes something these changes don't do at all, or credits them with work "
    "that isn't in the diff.",
    "wrong_fact": "A name, default, value, condition or number is not what the diff shows.",
    "reversed": "Before and after are swapped, or it says the opposite of what the diff does.",
    "too_broad": "It claims for all of several classes, routes or cases what holds for some.",
    "hidden_break": "Something that worked before now fails or needs a change, and the entry "
    "doesn't say so or isn't under Breaking Changes.",
    "false_alarm": "It is under Breaking Changes or Removed, but nothing readers had stops "
    "working.",
    "not_for_readers": "It describes tests, refactoring or internals no reader can notice.",
    "exposes_a_gap": "It explains how a security gap could have been used.",
}

REVIEW_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "problem": {"type": "STRING", "enum": ["none", *PROBLEMS]},
        "explanation": {"type": "STRING"},
        "quote": {"type": "STRING"},
        "section": {"type": "STRING", "enum": SECTIONS},
        "text": {"type": "STRING"},
    },
    "required": ["problem", "explanation", "quote", "section", "text"],
    "propertyOrdering": ["problem", "explanation", "quote", "section", "text"],
}
CHOICE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "reason": {"type": "STRING"},
        "better": {"type": "STRING", "enum": ["A", "B", "same"]},
    },
    "required": ["reason", "better"],
    "propertyOrdering": ["reason", "better"],
}
LIST_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "repeats": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "entry": {"type": "INTEGER"},
                    "same_as": {"type": "INTEGER"},
                },
                "required": ["entry", "same_as"],
            },
        },
        "contradictions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"entry": {"type": "INTEGER"}, "with": {"type": "STRING"}},
                "required": ["entry", "with"],
            },
        },
    },
    "required": ["repeats", "contradictions"],
}


@dataclass
class Reviewed:
    """The entries after the review, and what the reviewer did, for the pull request."""

    entries: List[Entry]
    log: List[str] = field(default_factory=list)


def _plain(text: str) -> str:
    """Code without diff markers or spacing, to compare a quote with a diff."""
    return re.sub(r"\s+", "", re.sub(r"(?m)^[+\- ]", "", text))


def _is_quoted(quote: str, evidence: str) -> bool:
    wanted = _plain(quote)
    return len(wanted) >= 10 and wanted in _plain(evidence)


@dataclass
class Look:
    """What came of looking at one entry."""

    entry: Entry
    note: str = ""
    # Set when the entry had nothing true to tell, so its correction is a new entry
    replaced: bool = False


def review_entry(
    api_key: str, rules: str, entry: Entry, changes: List[Change], checker: ClaimChecker
) -> Look:
    """The entry as it should be, and what was wrong with it."""
    evidence = "\n".join(change.evidence() for change in changes if change.name in entry.changes)
    checklist = "\n".join(f"- {name}: {text}" for name, text in PROBLEMS.items())
    try:
        found = ask(
            api_key,
            f"""{rules}

Someone else wrote the entry below. Check it against the evidence for these problems, one by one:
{checklist}

Most entries are right: then the problem is "none", and you return the entry unchanged. Leaving out
detail and plain wording are not problems. If there is one, name the worst, explain it in one
sentence, quote one line of the diff that proves it exactly as it stands there, and return the whole
entry corrected, changing nothing that is right. To show that something breaks, quote the line it
relied on, now removed.

[{entry.section}] {entry.text}

Looked up in the code, so this is certain. {checker.history(entry.text)}

{evidence}""",
            REVIEW_SCHEMA,
            model=REVIEWER_MODEL,
        )
    except GenerationFailed:
        return Look(entry)
    if found["problem"] == "none":
        return Look(entry)

    note = f"{found['problem'].replace('_', ' ')}: {found['explanation']}"
    corrected = Entry(found["section"], found["text"], entry.changes)
    unchanged = (corrected.section, corrected.text) == (entry.section, entry.text)
    # A later change in the same release can rename what these changes add.
    if stale := checker.not_released(corrected.text, entry.text):
        return Look(entry, f"Left as it is, {', '.join(stale)} is not in the release. {note}")
    if found["problem"] == "hidden_break" and (new := checker.never_shipped(found["explanation"])):
        return Look(entry, f"Left as it is, readers never had {', '.join(new)}. {note}")
    if corrected.section == "Breaking Changes" != entry.section and not checker.shipped_line(
        found["quote"]
    ):
        return Look(entry, f"Left as it is, what changed was not in the last release. {note}")
    if unchanged or not _is_quoted(found["quote"], evidence) or checker.doubts(corrected.text):
        entry.doubts.append(f"the reviewer says {note}")
        return Look(entry, f"Not proven, flagged. {note}")
    if not _is_better(api_key, rules, corrected, entry, evidence, checker):
        return Look(entry, f"Left as it is, the writer disagreed. {note}")
    replaced = found["problem"] in ("invented", "not_for_readers")
    return Look(corrected, f"Corrected. {note} Before: {entry.text}", replaced)


def _is_better(
    api_key: str, rules: str, new: Entry, old: Entry, evidence: str, checker: ClaimChecker
) -> bool:
    """Whether the model that wrote the entry prefers the correction, not knowing which is which."""
    # The order depends on the text, so neither place means "the correction".
    new_first = sum(map(ord, new.text)) % 2 == 0
    first, second = (new, old) if new_first else (old, new)
    try:
        choice = ask(
            api_key,
            f"""{rules}

Two people wrote an entry for the same change. Which one does the evidence support better? Compare
what they claim, not how they put it. Answer "same" if both are right.

A: [{first.section}] {first.text}
B: [{second.section}] {second.text}

Looked up in the code, so this is certain. {checker.history(f"{first.text} {second.text}")}

{evidence}""",
            CHOICE_SCHEMA,
        )
    except GenerationFailed:
        return False
    return choice["better"] == ("A" if new_first else "B")


def review_together(api_key: str, rules: str, entries: List[Entry], other_notes: str) -> Reviewed:
    """Read all the entries at once: leave out repeats, and flag what contradicts."""
    numbered = "\n".join(f"{i}. [{e.section}] {e.text}" for i, e in enumerate(entries))
    try:
        found = ask(
            api_key,
            f"""{rules}

These are all the entries of one release. Look for two problems only:
- repeats: an entry that tells the reader nothing another one doesn't already say, also in other
  words or in another section. Give the number of the one to leave out, the less complete one, and
  in same_as the number of the other, or -1 when it is in the other notes. Two fixes in the same
  place are not a repeat.
- contradictions: an entry that can't be true together with another. Quote the other.
Most lists have neither.

{numbered}

<other_notes>
{other_notes or "none"}
</other_notes>""",
            LIST_SCHEMA,
            model=REVIEWER_MODEL,
        )
    except GenerationFailed:
        return Reviewed(entries)

    log = []
    kept: Dict[int, Entry] = dict(enumerate(entries))
    for clash in found["contradictions"]:
        if entry := kept.get(clash["entry"]):
            entry.doubts.append(f"the reviewer says it contradicts: {clash['with']}")
            log.append(f"Contradiction, flagged. {entry.text} Against: {clash['with']}")
    # One at a time: of two that repeat each other, only one may go.
    for repeat in found["repeats"]:
        entry, other = kept.get(repeat["entry"]), kept.get(repeat["same_as"])
        in_other_notes = repeat["same_as"] == -1 and other_notes
        if entry is None or entry.doubts or not (other or in_other_notes) or other is entry:
            continue
        others = "\n".join(e.line() for n, e in kept.items() if n != repeat["entry"])
        reason = f"Repeats: {other.text if other else 'the other notes'}"
        if confirm_drop(api_key, entry, reason, f"{other_notes}\n{others}"):
            del kept[repeat["entry"]]
            log.append(f"Left out a repeat ({', '.join(entry.changes)}). {entry.text}")
    return Reviewed([kept[n] for n in sorted(kept)], log)


def review(
    api_key: str,
    rules: str,
    entries: List[Entry],
    changes: List[Change],
    other_notes: str,
    checker: ClaimChecker,
) -> Reviewed:
    """Correct what can be proven wrong, flag what can't, and leave out repeats."""
    with ThreadPoolExecutor(PARALLEL_CALLS) as pool:
        looked = list(
            pool.map(lambda e: review_entry(api_key, rules, e, changes, checker), entries)
        )
    log = [f"({', '.join(look.entry.changes)}) {look.note}" for look in looked if look.note]

    # A made-up entry is corrected into what its changes really do. Others often say that already.
    kept = [look.entry for look in looked]
    for look in looked:
        if look.replaced:
            others = "\n".join(entry.line() for entry in kept if entry is not look.entry)
            notes = f"{other_notes}\n{others}"
            if confirm_drop(api_key, look.entry, "Another entry tells this.", notes):
                kept = [entry for entry in kept if entry is not look.entry]
                log.append(f"Left out, another entry tells it: {look.entry.text}")
    together = review_together(api_key, rules, kept, other_notes)
    return Reviewed(together.entries, log + together.log)


def leave_out_repeated_steps(
    api_key: str, steps: List[str], handwritten: str
) -> Tuple[List[str], List[str]]:
    """The upgrade steps that say something new, and what was left out."""
    entries = [Entry("Changed", step, []) for step in steps]
    together = review_together(
        api_key,
        "These are the steps someone who runs their own Rhesis deployment follows to upgrade.",
        entries,
        handwritten,
    )
    return [entry.text for entry in together.entries], together.log


BREAK_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "reason": {"type": "STRING"},
        "affects_readers": {"type": "BOOLEAN"},
        "text": {"type": "STRING"},
    },
    "required": ["reason", "affects_readers", "text"],
    "propertyOrdering": ["reason", "affects_readers", "text"],
}


def _removed_in(item: Break, changes: List[Change], checker: ClaimChecker) -> List[Change]:
    """The changes that took the name out.

    A removed line with the name in it is not enough: `scope` is in many. For a class's own field,
    the class has to have it before the change and not after.
    """
    name = re.escape(re.split(r"[ ./]", item.name.rstrip("/{}"))[-1])
    candidates = [c for c in changes if re.search(rf"(?m)^-(?!-- ).*(?<!\w){name}(?!\w)", c.diff)]
    fields = [place.split(".") for place in item.places if re.fullmatch(r"\w+\.\w+", place)]
    if not fields:
        return candidates
    return [
        change
        for change in candidates
        if any(
            member in checker.members(owner, f"{change.sha}^")
            and member not in checker.members(owner, change.sha)
            for owner, member in fields
        )
    ]


def tell_breaks(
    api_key: str, rules: str, missing: List[Break], changes: List[Change], checker: ClaimChecker
) -> Reviewed:
    """An entry for each break the notes don't tell, written from the change that caused it.

    What the model can't explain is flagged, because the code shows that it happened.
    """
    # One change often breaks several things, and readers need to hear of it once.
    together: Dict[Any, List[Break]] = {}
    causes: Dict[Any, List[Change]] = {}
    for item in missing:
        caused_by = _removed_in(item, changes, checker)
        owners = frozenset(place.rsplit(".", 1)[0] for place in item.places)
        key = caused_by[0].sha if caused_by else (item.what, owners)
        together.setdefault(key, []).append(item)
        known = causes.setdefault(key, [])
        known += [change for change in caused_by if change not in known]

    def tell(key: Any) -> Tuple[List[Entry], str]:
        items, caused_by = together[key], causes[key]
        shown = "\n".join(f"- {item}" for item in items)
        listed = "; ".join(map(str, items))
        names = [change.name for change in caused_by]
        evidence = "\n".join(change.evidence() for change in caused_by[:3])
        try:
            answer = ask(
                api_key,
                f"""{rules}

Comparing the code with the last release shows this, and the notes don't tell it:
{shown}

Decide whether readers can have used it. They can when it is public, documented, or part of a
request or response. They can't when it was only ever used inside Rhesis. When unsure, they can.
If so, write one entry for Breaking Changes about this and nothing else, one to three sentences
without a heading: what is gone or different, naming every item in the list, and what to use or do
instead if the evidence shows it. Never make up a replacement. The API ignores request fields it
doesn't know, so say that a removed one is ignored now, unless the evidence shows it is refused.

{evidence or "No single change was found that did it, so say only what the comparison shows."}""",
                BREAK_SCHEMA,
                model=REVIEWER_MODEL,
            )
        except GenerationFailed:
            answer = {"affects_readers": True, "text": "", "reason": ""}
        if not answer["affects_readers"]:
            return [], f"Not told, judged to affect nobody. {listed}. {answer['reason']}"
        text = answer["text"]
        if "###" not in text and not untold(items, text):
            return [Entry("Breaking Changes", text, names)], f"Added a break. {listed}"
        flagged = [Entry("Breaking Changes", f"`{i.name}`: {i.what}.", names) for i in items]
        for entry in flagged:
            entry.doubts.append("found by comparing the code, but nothing explains it")
        return flagged, f"Flagged, found by comparing the code. {listed}"

    with ThreadPoolExecutor(PARALLEL_CALLS) as pool:
        told = list(pool.map(tell, together))
    return Reviewed([entry for found, _ in told for entry in found], [note for _, note in told])
