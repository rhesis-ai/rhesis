# Test the agent in CI

For a developer who wants the agent's tests to run on every pull request. It needs `@endpoint` on the
entry function and a test set file in `.rhesis/test-sets/` with at least 8 tests. One or two can
never show `worse`. If either is missing, make it first (`dev-cycle.md`) and see one run pass on this
machine.

## GitHub

Write `.github/workflows/rhesis.yml`. Change the agent function, the Python version, the install step
and the agent's own keys to what the repository uses, and `main` if the default branch has another
name:

```yaml
name: Agent tests
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
  pull-requests: write
concurrency:
  group: rhesis-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
jobs:
  rhesis:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v6
        with:
          python-version: '3.12'
      - run: pip install -r requirements.txt
      - uses: rhesis-ai/rhesis-action@v2
        with:
          agent: my_agent.app:chat
          api-key: ${{ secrets.RHESIS_API_KEY }}
          project-id: ${{ vars.RHESIS_PROJECT_ID }}
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

- Keep the `push` part. Pull requests are compared with the run on the default branch.
- `rhesis-sdk` must be in what the install step installs. With uv, add `command: uv run rhesis`.
- With several test set files, name one with `test-set: <file name>`.
- A self-hosted Rhesis needs `base-url`, at an address GitHub's runners can reach.
- Never use `pull_request_target`. It runs a fork's code with access to the secrets.

Then tell the developer what only they can do, in the repository's settings under **Secrets and
variables → Actions**:

- the secret `RHESIS_API_KEY`, an API token they create in this Rhesis project
- the variable `RHESIS_PROJECT_ID`. It is no secret: find the id with `rhesis tool list_projects` and
  give it to them
- a secret for each key the agent needs

Don't ask for the keys in the chat, and don't copy them out of `.env`.

Say this too: the tests run the agent's tools for real, so writes belong on a test copy, and each
check makes the number of tests times 3 conversations.

To check the files only, without a key, use `rhesis-ai/rhesis-action/validate@v2` after the checkout.

Two more actions take the same inputs, without `comment`. Offer one when the developer describes the
problem it solves, in its own workflow file beside `rhesis.yml`:

| To | Action | What differs |
|---|---|---|
| Notice when a model provider changes something | `rhesis-ai/rhesis-action/drift@v2` | On a `schedule`, with `issues: write`. No `fail-on` |
| Know whether the agent can be tricked | `rhesis-ai/rhesis-action/red-team@v2` | On a `schedule` or before a release, never on `pull_request`. Needs `purpose`, one sentence on what the agent does, or a `test-set` of the developer's own attacks. `fail-on` is `worse` or `any` |

`red-team` really attacks the agent. First check its tools, and tell the developer if one sends, pays
or deletes something outside a test copy.

Workflows: https://docs.rhesis.ai/docs/github-actions

## Other CI systems

Set `RHESIS_API_KEY` and `RHESIS_PROJECT_ID` in the job, with the repository's full git history.
Set `CI=true` too if the system doesn't, as in Azure Pipelines. Without it the default branch's runs
aren't recognised.

| Where | Command |
|---|---|
| Pull or merge request | `rhesis run my_agent.app:chat --dev --baseline default-branch --fail-on worse` |
| Default branch, after a merge | `rhesis run my_agent.app:chat --fail-on worse` |
| Files only, needs no key | `rhesis sync --check` |

Exit code 2 means worse, and 1 that the run did not complete or could not be compared.
