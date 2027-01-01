# Instrument the agent

Show every change to the developer as a diff. Keep it to a few lines in the agent's own code, and
keep its functions as they are: their callers stay unchanged. The agent needs `rhesis-sdk` in its
own dependencies (`uv add rhesis-sdk`); `rhesis run` then connects and starts it
(`dev-cycle.md` step 5).

## An agent inside a service

An agent that runs inside a web app or a worker (a chat route, a Celery task) is connected the
same way: put `@endpoint` on a function that runs one turn in-process (often one already exists
next to the task) and name that function in `rhesis run`. A web app that should keep running
as it is creates `client = RhesisClient.from_environment()` at module level and calls
`client.start_connector()` from its startup (`lifespan`) instead. Probes read the service's
database the same way.

## Python: endpoint, probe, tag

```python
from rhesis.sdk import ProbeContext, current_test, endpoint, probe


# The agent's own function, unchanged: the mapping says which argument the test's message and
# conversation id go to. A plain string return is the reply.
@endpoint(request_mapping={"question": "{{ input }}", "thread_id": "{{ session_id }}"})
def ask(question: str, thread_id: str = "default") -> str:
    ...  # the agent's existing code


def issue_refund(order_id: str, amount: float) -> None:
    test = current_test()  # None outside a Rhesis test
    db.execute(
        "insert into refunds (order_id, amount, tag) values (?, ?, ?)",
        (order_id, amount, test.tag if test else None),
    )


@probe(partitioned=True, description="Refunds per order written by this test")
def refunds(ctx: ProbeContext) -> dict:
    rows = db.execute(
        "select order_id, count(*) from refunds where tag = ? group by order_id", (ctx.tag,)
    )
    return {f"orders/{order_id}": {"refunds": n} for order_id, n in rows}
```

- `@endpoint` goes on the function a user's message enters. Map its own argument names with
  `request_mapping`; a function that already takes `input` and `session_id` needs no mapping.
  It may return a string (the reply) or a dict with `output`; a dict with the reply elsewhere
  takes `response_mapping` (`{"output": "$.answer"}`).
- The function can be sync, `async`, or stream its reply with `yield`. Leave it as it is: tests
  call it side by side either way. For a method, decorate it on the object, not in the class:
  `ask = endpoint(name="support_bot")(bot.ask)`.
- `rhesis run` loads the env file and this checkout's environment (`local-<checkout id>`), so
  the module loads nothing itself and creates no client: `@endpoint` and `@probe` make one from
  the environment. Started some other way, the SDK still finds that environment from
  `.rhesis/settings.local.json`. Without `RHESIS_API_KEY` in the environment the decorators do
  nothing, and the agent runs as usual.
- A probe returns a JSON object of the state it read. Rhesis reads it before and after each
  test, and each changed key becomes an effect a rule can check (`{"on": "effect", "name":
  "refunds"}`, field `attributes.ai.effect.delta`).
- `partitioned=True` only when the probe reads by `ctx.tag`, so tests can run side by side.
  Otherwise leave it out: the run then plays one test at a time.
- `current_test().tag` is the same string as `ctx.tag`. Write it next to whatever the agent
  changes, so the probe finds this test's writes and nothing else.

When the agent keeps its data in a file, give each test its own copy instead of a tag column. In a
test, connect to the copy; everywhere else, to the file the agent uses today. Keep how it finds that
file, such as an environment variable, or the deployed agent opens another database:

```python
def agents_database() -> Path:
    return Path(os.environ.get("APP_DB", DEFAULT_DB))  # the agent's own code, unchanged


def database_path(tag: str | None = None) -> Path:
    test = current_test()
    tag = tag or (test.tag if test else None)
    if tag is None:
        return agents_database()
    copy = Path(tempfile.gettempdir()) / "agent-tests" / f"{tag.replace(':', '_')}.db"
    with _lock:  # a threading.Lock(): tools run in threads
        if not copy.exists():
            copy.parent.mkdir(exist_ok=True)
            shutil.copy(agents_database(), copy)
    return copy
```

The probe reads `database_path(ctx.tag)` and is `partitioned=True`.

## Steps inside the agent

Once it is traced, the agent sends its conversations to Rhesis whenever it runs with the Rhesis key,
also outside a test. They hold what people wrote and what the tools returned. Tell the developer so.
`RHESIS_DISABLE_CONTENT_CAPTURE=true` leaves those texts out. Don't set it for test runs, because the
checks read them.

`@endpoint` and `@observe` spans carry their code location (`code.file.path`,
`code.line.number`, `code.function.name`), so a failure points at a file and function.

- **LangGraph, LangChain, Pydantic AI, Google ADK, Haystack, OpenAI Agents SDK, Microsoft Agent
  Framework:**
  `from rhesis.sdk.telemetry import auto_instrument` then `auto_instrument()` before the graph or
  agent is built. Tool, model and agent spans then come by themselves.
- **CrewAI, plain Python:** decorate the tool functions with
  `@observe.tool(name=..., tool_type="function")`, model calls with
  `@observe.llm(provider=..., model=...)` and lookups with `@observe.retrieval(backend=...)`
  (`from rhesis.sdk import observe`). The names are free text; use what the code uses. A rule can
  only target a tool whose calls are spans. A decorated model call records no token counts, so the
  run can't say what the agent itself cost.
- When you open a span by hand, set the three `code.*` attributes yourself.

## Agents not written in Python

See `dev-other-languages.md`.
