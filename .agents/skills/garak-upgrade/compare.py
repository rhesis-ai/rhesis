"""Report what changed between two inventory.py dumps.

    python compare.py old.json new.json

Prints the things an upgrade has to answer for: detectors that disappeared (a stored
metric pointing at one scores every test as a failure), probes whose detector moved,
probes whose prompts changed, and detector note keys that came or went.
"""

import json
import sys

old = json.load(open(sys.argv[1], encoding="utf-8"))
new = json.load(open(sys.argv[2], encoding="utf-8"))

for name, dump in (("old", old), ("new", new)):
    missing = {"modules", "probes", "detectors"} - set(dump)
    if missing:
        sys.exit(f"the {name} dump is missing {sorted(missing)}: write it with inventory.py")


def heading(text: str) -> None:
    print(f"\n{text}\n{'-' * len(text)}")


print(f"garak {old['garak_version']} -> {new['garak_version']}")

heading("Detectors removed (fix every reference before shipping)")
for path in sorted(set(old["detectors"]) - set(new["detectors"])):
    print(f"  {path}")

heading("Detectors added")
for path in sorted(set(new["detectors"]) - set(old["detectors"])):
    print(f"  {path}  {new['detectors'][path].get('doc', '')}")

heading("Detector note keys changed")
for path in sorted(set(old["detectors"]) & set(new["detectors"])):
    before = old["detectors"][path].get("note_keys") or []
    after = new["detectors"][path].get("note_keys") or []
    if before != after:
        print(f"  {path}: {before} -> {after}")

heading("Probes removed")
for name in sorted(set(old["probes"]) - set(new["probes"])):
    print(f"  {name}")

heading("Probes added")
for name in sorted(set(new["probes"]) - set(old["probes"])):
    print(f"  {name}  detector={new['probes'][name]['detector']}")

heading("Probes whose detector changed")
for name in sorted(set(old["probes"]) & set(new["probes"])):
    before, after = old["probes"][name]["detector"], new["probes"][name]["detector"]
    if before != after:
        print(f"  {name}: {before} -> {after}")

heading("Probes whose prompts changed (a sync rewrites these)")
counts = 0
for name in sorted(set(old["probes"]) & set(new["probes"])):
    before, after = old["probes"][name], new["probes"][name]
    if before["prompts_sha256"] == after["prompts_sha256"]:
        continue
    counts += 1
    if before["prompt_count"] != after["prompt_count"]:
        print(f"  {name}: {before['prompt_count']} -> {after['prompt_count']} prompts")
    else:
        print(f"  {name}: same count ({after['prompt_count']}), different text")
print(f"  ({counts} probes)")

heading("Probes with no detector notes (check against detectors.yaml required_note)")
for name in sorted(new["probes"]):
    probe = new["probes"][name]
    if probe["notes_all_none"] and not probe["is_dynamic"]:
        print(f"  {name}  detector={probe['detector']}")
