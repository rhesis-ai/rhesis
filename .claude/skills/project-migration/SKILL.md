---
name: project-migration
description: Copy a Rhesis project (endpoints, requirements, metrics, tests, test sets and their links) from one Rhesis instance to another with rhesis migrate. Use when asked to migrate, copy or move a project between instances, e.g. from cloud to a self-hosted deployment.
---

# Project migration (`rhesis migrate`)

The backend has no export or import feature, so the tool replays the REST API. It reads the
source once into a snapshot. Then it plans against the target, applies, and verifies. Every
step is safe to run again.

Use the tool, not the Rhesis MCP server. MCP talks to one instance at a time, can't pace
requests, and can't resume after a failure.

## What gets copied

- **The project's parameter schema** (the fields experiments fill in). Fields are matched by
  name; a field only the target has is kept, and an empty source schema changes nothing.
- **Experiments,** with their whole version history. Versions are replayed in order, so they
  keep their names (`v1`, `v2`, ...). Matched by name; a target experiment whose history
  already differs from the source is left alone and reported, and so is one whose versions the
  target saves differently (a field its schema lacks).
- **Environments.** Each one points at the same version of the copied experiment; registered
  but unbound names are registered. The built-in names never need registering.
- **Endpoints.** The full config: URL, headers, request and response mappings. A header that
  holds a literal credential (not a `{{ template }}`) is copied as it is and flagged in a note.
- **Requirements.** Parents are created before their children, and impact is kept.
- **Custom metrics.** These are the project-scoped ones, plus any metric created at org
  level that a requirement or test set links to. That one is copied into the project.
- **Sources,** with their extracted text, type and metadata (minus the source instance's
  file storage path and hash).
- **Topics and categories** used by the tests.
- **Every test in the project,** including tests that belong to no set, multi-turn tests, and
  older tests with no project that sit in one of its sets. Each test keeps its prompt,
  `test_parameters`, `test_metadata` and `test_configuration`.
- **Test sets.** A test that sits in several sets stays one test.
- **Links.** Requirement→metric, requirement→source (with its note), test set→test and test
  set→metric.

**Not copied:**
- **Endpoint secrets** (`auth_token`, `client_secret`). The API never returns them, so they
  must be pasted into the target UI afterwards.
- **Test sets kept in a file** (`.rhesis/test-sets/`), with their tests and the metrics the file
  defines. They come from the file: connect the repository to the target and run `rhesis sync`
  after `apply`. They show as `skipped` with a note. A test that also sits in another test set, or
  a metric a requirement uses too, is copied for that.
- **SDK endpoints.** A running connector registers them, so point the connector at the target
  instead. They show as `skipped` with a note.
- **A source's original file.** Only its extracted text is copied; the create route takes no file.
- **Another user's private experiments.** The API hides them from the key, so they aren't in
  the snapshot. An environment pointing at one is reported and must be bound by hand.
- **Built-in metrics.** Each instance seeds its own. Links to them are matched on the target by
  name and `class_name`.
- **History and ownership.** Test runs, results, traces, annotations, tags, files, project
  members, owners and assignees. Every record ends up owned by the target key's user.
- **Code metrics, when the target has no code runner.** It refuses them, so turn the runner on
  first (`CODE_RUNNER_URL`).
- **A metric's judge model** (`model_id`). Copied metrics use the target org's default model.

## Runbook

Keys come from the environment only. Never write them to a file, a command that gets saved, or
a commit. If the user pasted keys into chat, tell them to rotate the keys afterwards.

```bash
export RHESIS_SRC_API_KEY=...   # key on the source instance
export RHESIS_DST_API_KEY=...   # key on the target instance
```

1. **Preflight.** The target project must already exist, so ask the user to create it in the
   target UI. The API can't delete a project, so don't create a throwaway one there for testing.
   Get both project IDs (`GET /projects/`).
2. **Snapshot.** Read the counts it prints back to the user, and pass on any `note:` lines (for
   example, a requirement that was deleted on the source but is still used by tests; it gets
   recreated).
   ```bash
   rhesis migrate snapshot --src-url https://api.rhesis.ai --src-project <src-id>
   ```
3. **Plan.** It's a dry run with zero writes. Show the table to the user and **get a yes before
   any write**, especially on a customer's instance.
   ```bash
   rhesis migrate plan --snapshot <file> --dst-url <target-api-url> --dst-project <dst-id>
   ```
4. **Trial.** Run `apply ... --limit 5` and have the user check the result in the target UI.
   `--limit` must be 1 or more.
5. **Apply.** Run it in the background. At the default 2 writes per second, 500 tests take about
   10 minutes.
6. **Verify.** It must end with `VERIFY OK`. A second `plan` must show everything as
   `unchanged`/`linked` (or `skipped` for SDK endpoints). Its count table compares what the
   plan expects with what the target holds.
7. **After.**
   - The user pastes endpoint secrets into the target UI. `apply` lists the endpoints that need one.
   - Run one small test set on both instances and compare. This proves the target can reach the
     endpoint and that its default judge model scores the copied metrics.

## Files

Snapshots and state go to `~/.config/rhesis/migrate/` by default. Change it with `--work-dir`,
which goes before the step: `rhesis migrate --work-dir <folder> plan ...`. A migration started
with the old `./rh project-migrate` has its state in `playground/project-migrate/`: pass that
folder to resume it.
- `snapshots/<host>-<project>/<timestamp>.json`
- `state/<host>-<project>.json`

Snapshots contain the customer's test data. They must never be committed, attached to a PR, or
quoted in public text.

## How it stays safe

- **Paced.** One request at a time. By default 5 reads and 2 writes per second per host, set
  with `--read-rps` and `--write-rps`.
- **Backoff.**
  - A 429 honors `Retry-After`.
  - On a read or `PUT`, a 5xx or network error backs off exponentially. After 6 failed tries
    the run stops, with state saved.
  - On a `POST`, a 5xx counts as an unclear outcome (see below).
  - Any other 4xx stops right away and prints the request.
- **Write-ahead state.** Each create is saved as `pending` before the POST and `done` after it.
  Changes are appended to `<state>.journal` and folded into the state file at the start and end
  of each run. A lock file stops two `apply` runs from overlapping.
- **No blind POST retries.** If a POST's outcome is unclear (timeout, broken connection, 5xx),
  the tool looks the record up first, and adopts it if it's there. So a laptop going to sleep
  mid-run is harmless: run `apply` again.
- **Matching without state.**
  - Named entities match by name in the target project.
  - Tests match by a hash of prompt, expected response, requirement, topic, category,
    `test_parameters`, `test_metadata` and `test_configuration`.
- **Updates, not just skips.** A changed source record gets a `PUT` with only the changed
  fields. A key removed from a dict field (headers, mappings, metadata) counts as a change.
  Two cases are not propagated:
  - a field cleared to empty on the source, because empty values are never sent;
  - a removed link, parameter field or environment. By default nothing is removed: extra links
    are reported and left alone, and parameter fields and environments only on the target are
    kept. Pass `--prune` to
    `plan`/`apply` to remove them too. Run `plan --prune` first: it names every link it would
    remove. A link to a source missing from the snapshot is never pruned.

## Problems you may hit

| Symptom | Cause / fix |
|---|---|
| `ABORTED: another apply holds ….lock` | Another `apply` is still running (check `ps`). Wait for it; don't delete the lock |
| `target has 2 Xs named '…'` | Duplicate names on the target. Rename or delete one in the UI, then re-run |
| `source has duplicate … names` | Names are the match key. Rename on the source and take a new snapshot |
| `HTTP 403` on every call | Wrong key for that instance, or a proxy blocking the client. The tool sends its own User-Agent because some proxies block Python's default one |
| `HTTP 400` on a list call | `limit` above 100. The tool pages at 100 |
| `experiment '…' was not replayed further` | The target's history differs, or it rejected or changed a version (a field its schema lacks or types differently). Align the schema or fix the experiment by hand, then re-run |
| `experiment '…' could not be updated (HTTP 403/409)` | 403: another user owns the target copy. 409: it can't be made private while an environment points at it |
| Counts differ in `verify` | Read the plan table above it: it lists what's still missing |

## Code

`sdk/src/rhesis/sdk/cli/migrate_command.py` and `sdk/src/rhesis/sdk/cli/migrate/`, with tests in
`tests/sdk/cli/migrate/`. `apply` needs macOS, Linux or WSL, because the state lock uses `fcntl`.
The command comes with `rhesis-sdk`; in this repo, run it from `sdk/` with `uv run rhesis migrate`.
The tests run against an in-memory fake Rhesis server, so no backend or Docker is needed:

```bash
cd sdk && uv run pytest ../tests/sdk/cli/migrate
```
