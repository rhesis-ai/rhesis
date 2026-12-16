# First run in a repo: instance, sign-in, models

## Where the choice is kept

`rhesis init` writes `.rhesis/settings.local.json` at the repo root and keeps it out of git
(through `.git/info/exclude`). It holds this developer's choice:

```json
{"instance": "cloud", "api_url": "https://api.rhesis.ai", "project_id": "…", "project_name": "support-agent", "checkout_id": "…"}
```

- `.rhesis/settings.json` is optional and shared. A team may commit it. It never sets the URL.
- `RHESIS_BASE_URL` and `RHESIS_PROJECT_ID` in the environment win over both files.
- `rhesis init --show` prints what is in effect. `configured: false` means nobody chose yet:
  ask the one question. Otherwise use what is there.
- Every `rhesis` command and `rhesis mcp` call says which checkout (`checkout_id`, made once)
  and git branch it comes from. Rhesis finds the project from the repository and groups the
  work by checkout and branch, so no command needs an id.
- `rhesis init` (also `--show`) and `rhesis login` make this checkout's work the current one.
  The plugin's MCP server, which cannot see your checkout, then acts for it.
- The CLI and `rhesis mcp` read these files on every call, so switching needs no restart.
- The Claude Code plugin's MCP server always talks to the instance set in the plugin (Rhesis
  cloud unless the developer changed it). When the repo's instance differs, tell the developer
  and use the `rhesis` CLI for this repo.

## Cloud

`rhesis init --cloud`. Sign in on first use. A new account has the default Rhesis model, so
Penelope and the judges run with no provider key, within the account's usage limits.

## Local

1. The developer starts Rhesis on their machine (`./rh start` in a clone of the Rhesis repo).
2. `rhesis init --local`, with `--url <its API URL>` when it does not run at
   `http://localhost:8080` (the developer tells you the address; run it yourself). An instance on
   this machine (localhost, 127.x, ::1) needs nothing more. Any other address receives
   credentials only after the developer confirms it with `rhesis init` themselves, or from
   `RHESIS_BASE_URL` in the environment.
3. It needs a working model. `rhesis init --show` (its `work`) and `check_agent` report
   `no_model` when there is none. Offer the two fixes from the answer:
   - Sign in to the developer's Rhesis cloud account: open the Models page link in the fix, or
     run `rhesis link-cloud`. The local instance then uses the cloud account's models.
   - Add their own provider on the Models page.

## Sign-in

- In Claude Code the developer runs `/mcp`, selects `plugin:rhesis:rhesis` and authenticates.
  Other MCP clients that support OAuth open the browser consent page on their own.
- Any other agent: run `rhesis login` yourself (it opens the browser and waits up to 5 minutes
  for the developer to click Allow). Do not add `--no-browser` unless the developer's browser is
  on another machine: the link only works while that command is still waiting. Tell the developer the
  page opened; do not hand them the command. The sign-in is stored for the CLI and `rhesis mcp`.
  `rhesis whoami` shows who is signed in.
- `RHESIS_API_KEY` in the environment still works and wins over the stored sign-in. It is sent
  only to `RHESIS_BASE_URL`, or to Rhesis cloud when that is unset.
- Never ask the developer to paste a key into the chat, and never print one. The agent's own key
  reaches its `.env` through `rhesis connect`.

## When something is missing

| Answer | Do |
|---|---|
| "Not signed in" or 401 | `rhesis login`, then retry |
| "Not sending your Rhesis credentials to an unconfirmed address" | The address is not on this machine. Ask the developer to check it and run `rhesis init` themselves |
| `ambiguous_project` | Ask which project, then `rhesis init --project <id>` |
| `no_work_context` | Run `rhesis init --show` in the agent's repository, then retry |
| `no_model` | The two fixes above |
| `not_connected` | Start the agent with the env `rhesis connect` wrote, then `check_agent` |
| The MCP server is not connected, Rhesis says the SDK or connector is too old, or `rhesis mcp` reports `RHESIS_MCP_URL` | Run the `rhesis-update` skill (`/rhesis-update`), then retry |
