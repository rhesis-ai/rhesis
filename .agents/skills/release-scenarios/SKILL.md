---
name: release-scenarios
description: Run the release scenario suite (tests/scenarios, ./rh scenarios) on a release branch before a release, classify every failure, and write a short report. Run manually before a release, on the release branch; use when asked to check, test or gate a release candidate end to end.
---

# Release scenarios

Runs the end-to-end user journeys in `tests/scenarios` against a fresh dev stack built from the
release branch, and reports what passed, what failed and why. It only reports. **Never push,
merge, tag, release or deploy**, and never commit to the release branch.

The mechanics (commands, tiers, times, cost, output files, what each scenario covers) are in
`tests/scenarios/README.md`. Read it first; this skill is the procedure around it. Plan for about
two hours in all, setup included.

## 1. A worktree on the release branch

Ask which release branch to check if the person didn't say (`git branch -r --list 'origin/release/*'`).
From the main checkout, never with a bare `git worktree add`:

```bash
./rh worktree scenarios-<version>          # its own ports and container names
cd <the path it prints>
git fetch origin && git reset --hard origin/release/<version>
./rh dev status                            # confirm an offset and ports of its own
```

If `./rh worktree` says "no free port block", stop and tell the person. Don't borrow another
worktree's stack. The local branch `scenarios-<version>` is throwaway; never push it.

Start the stack as in the README's "Run it" section, with backend, worker and frontend running in
the background and logging to `tests/scenarios/out/logs/`. Wait until
`curl -s localhost:<backend port>/docs` answers. The first `./rh scenarios` writes the suite's
settings (mail catcher, usage quotas) at the end of `apps/backend/.env` and stops. Restart the
backend and worker, then run it again.

Check the model settings without printing them. In `apps/backend/.env`, `DEFAULT_GENERATION_MODEL`,
`DEFAULT_EXECUTION_MODEL` and the key for their provider must be set for the full tier, and
`GEMINI_API_KEY` for the travel agent. Test for presence only
(`grep -c '^NAME=.\+' apps/backend/.env`). Never echo, log or paste a value. If the full tier's settings are missing, run the core tier and say the full tier was skipped.

## 2. Run

```bash
./rh scenarios --seed --run <version>-core
./rh scenarios --tier full-only --run <version>-full
# stop the backend and worker you started; the upgrade run starts its own
./rh scenarios --from upgrade --yes --run <version>-upgrade
./rh scenarios --install
```

The first seeds a fresh install and runs the core tier; the second runs the real-model scenarios.
The third runs the core tier on the last release's data after upgrading it. It empties the
database, and `--yes` skips the question, so use it only in the worktree made for this check. The fourth checks a new user's `./rh start`. Each prints a summary and exits non-zero on
a failure. Run them in the background and wait for them to finish; don't poll.

## 3. Read every failure

For each failed scenario, read its outcome file first (`tests/scenarios/out/<run>/<id>.json`, the
`error` field names the first failed assertion), then its trace or video, then `api.jsonl`, then the
service logs in `tests/scenarios/out/logs/` around the failure time. The README's "Output" section
says what each file holds.

A failure the summary marks `known bug` is a tracked bug. List it as still open, not as a new
regression. Put every other failure in one of three groups.

- A regression is the product doing something wrong that a user would hit. Name the page or API,
  what happened and what should have happened.
- A flaky or environment failure is a timeout, a helper that didn't start, a real-model answer
  outside the scenario's limits or a port clash. Confirm it by rerunning only that scenario once
  (`./rh scenarios --only <id> --run <version>-rerun`, adding `--tier full` for a real-model id).
  If it passes on the rerun it is flaky; if it fails the same way, treat it as a regression.
- An intended change is the release changing the behaviour on purpose, leaving the scenario out of
  date. Check the release's `CHANGELOG.md` (`## [Unreleased]` or the release section) and the merged
  PRs before saying so, and name the entry. The scenario needs updating in a follow-up PR.

A scenario that fails only in the upgrade run is a regression in a migration. So is an upgrade
run that stops at the migration (its output is in `tests/scenarios/out/logs/upgrade-migrate.log`)
or ends with "did not read back whole" (the lines above the scenarios name the data). To rerun an
upgrade failure, start the backend and worker again and rerun with `--only` and without `--from`,
so the upgraded database stays. A failed install check is a regression too: this branch's compose
config or `.env.example` breaks a new install on the last release's images (see "Keep `main`
installable" in `AGENTS.md`); the check prints the service logs.

If the person points at a previous release's run output, compare it with this one using
`tools/compare.py` (see the README). A scenario labelled `broke` passed before and fails now.

## 4. Report and stop

Write a short report in the conversation:

- the release branch and commit, each run (fresh core, full, upgrade core, install) and its totals;
- each failure with its id and title, the classification, one line of evidence, and the paths to its
  outcome file and trace;
- what must be fixed before releasing (the regressions), and which scenarios need updating.

Then stop the backend, worker and frontend processes you started, run `./rh dev down`,
and offer to remove the worktree (`./rh worktree scenarios-<version> --remove`, from the main
checkout). Do not push, merge, release or deploy, whatever the results.
