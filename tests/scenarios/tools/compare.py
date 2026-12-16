"""Compare two scenario runs, for example the last release's run and this one.

    python3 tests/scenarios/tools/compare.py out/<old-run> out/<new-run> \
        [--ignore 'facts.compare.*'] [--out report.md]

Diffs the outcome files (out/<run>/<id>.json) leaf by leaf over `status`, `facts` and `user_errors`,
and labels each scenario `same`, `differs`, `fixed` (failed before, passes now), `broke` (passed
before, fails now) or `missing` (only one run has it). Paths look like
`facts.run.tests.<test>.verdict`; in --ignore, `*` matches within a segment and `**` across.
Exits 1 when a scenario broke.
"""

import argparse
import json
import re
import sys
from pathlib import Path


def flatten(value, prefix=""):
    if isinstance(value, dict):
        if not value:
            yield prefix, {}
        for k, v in value.items():
            yield from flatten(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(value, list) and value and all(isinstance(x, (dict, list)) for x in value):
        for i, v in enumerate(value):
            yield from flatten(v, f"{prefix}[{i}]")
    else:
        yield prefix, value


def glob_match(path, pattern):
    rx = re.escape(pattern).replace(r"\*\*", "§§").replace(r"\*", r"[^.]*").replace("§§", ".*")
    return re.fullmatch(rx, path) is not None


def diff(a, b, ignore):
    keep = ("status", "facts", "user_errors")
    fa = dict(flatten({k: a.get(k) for k in keep}))
    fb = dict(flatten({k: b.get(k) for k in keep}))
    return [
        (k, fa.get(k, "<absent>"), fb.get(k, "<absent>"))
        for k in sorted(set(fa) | set(fb))
        if fa.get(k, "<absent>") != fb.get(k, "<absent>")
        and not any(glob_match(k, p) for p in ignore)
    ]


def label(a, b, diffs):
    if a is None or b is None:
        return "missing"
    if a["status"] != b["status"]:
        return "fixed" if b["status"] == "passed" else "broke"
    return "differs" if diffs else "same"


def short(v, n=90):
    s = v if isinstance(v, str) else json.dumps(v, default=str)
    return s if len(s) <= n else s[: n - 1] + "…"


def sort_key(sid):
    return re.sub(r"\d+", "", sid), int(re.sub(r"\D", "", sid) or 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument(
        "--ignore", action="append", default=[], help="a path glob to leave out (repeatable)"
    )
    ap.add_argument("--out", help="write the report here as well")
    args = ap.parse_args()
    old, new = Path(args.old), Path(args.new)
    ids = sorted(
        {p.stem for d in (old, new) for p in d.glob("*.json") if not p.stem.startswith("_")},
        key=sort_key,
    )
    lines = [f"# {old.name} vs {new.name}", "", "| Id | Label | Differences |", "|---|---|---|"]
    detail, totals = [], {}
    for sid in ids:
        a = (
            json.loads((old / f"{sid}.json").read_text())
            if (old / f"{sid}.json").exists()
            else None
        )
        b = (
            json.loads((new / f"{sid}.json").read_text())
            if (new / f"{sid}.json").exists()
            else None
        )
        diffs = diff(a, b, args.ignore) if a and b else []
        lab = label(a, b, diffs)
        totals[lab] = totals.get(lab, 0) + 1
        lines.append(f"| {sid} | {lab} | {len(diffs)} |")
        if diffs:
            detail.append(f"\n### {sid} ({lab})\n")
            detail += [f"- `{p}`: {short(va)} → {short(vb)}" for p, va, vb in diffs[:60]]
            if len(diffs) > 60:
                detail.append(f"- … {len(diffs) - 60} more")
    lines.insert(2, "Totals: " + ", ".join(f"{k} {v}" for k, v in sorted(totals.items())) + "\n")
    text = "\n".join(lines + ["", "## Differences"] + detail) + "\n"
    if args.out:
        Path(args.out).write_text(text)
    print(text)
    return 1 if totals.get("broke") else 0


if __name__ == "__main__":
    sys.exit(main())
