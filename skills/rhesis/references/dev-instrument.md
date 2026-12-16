# Instrument the agent

Show every change to the developer as a diff. Keep it to a few lines in the agent's own code.
The agent needs `rhesis-sdk` installed and the environment `rhesis connect` wrote (see
`dev-cycle.md` step 6).

## An agent inside a service

An agent that runs inside a web app or a worker (a chat route, a Celery task) is connected the
same way: put `@endpoint` on a function that runs one turn in-process (often one already exists
next to the task), and run a small script that imports it and calls `client.connect()`, with
the service's settings loaded. Probes read the service's database the same way.

## Python: endpoint, probe, tag

```python
import os
from dotenv import load_dotenv

load_dotenv()  # or .env.rhesis, if rhesis connect wrote that
os.environ.setdefault("RHESIS_ENVIRONMENT", "local")  # .env sets local-<checkout id>

from rhesis.sdk import ProbeContext, RhesisClient, current_test, endpoint, probe

client = RhesisClient.from_environment()


@endpoint()
def handle(input: str, session_id: str | None = None) -> dict:
    ...  # the agent's existing entry point
    return {"output": answer, "session_id": session_id}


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


if __name__ == "__main__":
    client.connect()  # blocks; for a script that is not a web server
```

- `RHESIS_ENVIRONMENT=local-<checkout id>` (from `rhesis connect`) keeps this checkout's
  functions apart from a deployed agent's and from any other checkout of the repo. Runs and
  checks from this checkout go to that environment only.
- `@endpoint` on the function a user's message enters. Its return value is the reply.
- In a web app (FastAPI and the like), do not call `client.connect()`. Call
  `client.start_connector()` from the app's startup (`lifespan`), where the event loop runs.
- A probe returns a JSON object of the state it read. Rhesis reads it before and after each
  test, and each changed key becomes an effect a rule can check (`{"on": "effect", "name":
  "refunds"}`, field `attributes.ai.effect.delta`).
- `partitioned=True` only when the probe reads by `ctx.tag`, so tests can run side by side.
  Otherwise leave it out: the run then plays one test at a time.
- `current_test().tag` is the same string as `ctx.tag`. Write it next to whatever the agent
  changes, so the probe finds this test's writes and nothing else.

## Steps inside the agent

`@endpoint` and `@observe` spans carry their code location (`code.file.path`,
`code.line.number`, `code.function.name`), so a failure points at a file and function.

- **LangGraph, LangChain, Pydantic AI, AutoGen, Google ADK, Haystack:**
  `from rhesis.sdk.telemetry import auto_instrument` then `auto_instrument()` before the graph or
  agent is built. Tool, model and agent spans then come by themselves.
- **OpenAI Agents SDK in Python, CrewAI, plain Python:** decorate the tool functions with
  `@observe.tool()` and model calls with `@observe.llm(provider=..., model=...)`
  (`from rhesis.sdk import observe`). A rule can only target a tool whose calls are spans.
- When you open a span by hand, set the three `code.*` attributes yourself.

## Agents not written in Python

1. `connect_agent(runtime="other")`. The answer has `otlp` (exporter settings) and `bridge`.
2. Run `rhesis connect --otlp` in the agent's folder. It writes the agent's key plus
   `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_PROTOCOL`, `OTEL_EXPORTER_OTLP_HEADERS` and
   `OTEL_RESOURCE_ATTRIBUTES=deployment.environment=local-<checkout id>` to its env file. Load that file in
   the agent and turn on its OpenTelemetry GenAI instrumentation.
3. Write `bridge.code` to `bridge.file` (`rhesis_bridge.py`) and start it with `bridge.run`.
   The bridge is the `@endpoint` Rhesis calls. It posts `{"input", "session_id"}` to the
   agent's local HTTP server (`AGENT_URL`) with a `traceparent` header, so the agent's spans join
   the test's trace. Add `@probe` functions to the bridge.
4. `check_agent` says `traces_without_function` when spans arrive but no bridge is running.
5. After the first run, `rhesis trace` on a sample must show the agent's own spans (model calls,
   tool calls) under the bridge's span. If the summary warns `agent_steps_missing`, the export
   is not on yet.

### Turning on the export

Use the framework's OpenTelemetry instrumentation when it emits the GenAI conventions
(`gen_ai.operation.name` of `invoke_agent`, `chat`, `execute_tool`). When it has none, map the
framework's own spans. For the OpenAI Agents SDK in TypeScript, add this file, import it first
in the server, and run each request inside `withIncomingTrace(req.headers, ...)` so the spans
join the test's trace (`npm i @opentelemetry/api @opentelemetry/sdk-node
@opentelemetry/exporter-trace-otlp-proto`; remove any `setTracingDisabled(true)`):

```ts
// otel.ts: Agents SDK spans as OpenTelemetry GenAI spans, sent to OTEL_EXPORTER_OTLP_*.
import { NodeSDK } from '@opentelemetry/sdk-node';
import { OTLPTraceExporter } from '@opentelemetry/exporter-trace-otlp-proto';
import { context, propagation, trace, SpanStatusCode, type Span } from '@opentelemetry/api';
import { setTraceProcessors, setTracingDisabled, type TracingProcessor } from '@openai/agents';

const sdk = new NodeSDK({ traceExporter: new OTLPTraceExporter() });
sdk.start();
const tracer = trace.getTracer('agent');

function attributes(d: any): Record<string, any> {
  if (d.type === 'agent') return { 'gen_ai.operation.name': 'invoke_agent', 'gen_ai.agent.name': d.name };
  if (d.type === 'function')
    return { 'gen_ai.operation.name': 'execute_tool', 'gen_ai.tool.name': d.name,
      'gen_ai.tool.call.arguments': d.input ?? '', 'gen_ai.tool.call.result': d.output ?? '' };
  if (d.type === 'generation')
    return { 'gen_ai.operation.name': 'chat', 'gen_ai.request.model': d.model ?? '',
      'gen_ai.usage.input_tokens': d.usage?.input_tokens ?? 0,
      'gen_ai.usage.output_tokens': d.usage?.output_tokens ?? 0,
      'gen_ai.input.messages': JSON.stringify(d.input ?? []),
      'gen_ai.output.messages': JSON.stringify(d.output ?? []) };
  return {};
}

class OtelProcessor implements TracingProcessor {
  private spans = new Map<string, Span>();
  async onTraceStart() {}
  async onTraceEnd() {}
  async onSpanStart(span: any) {
    const parent = span.parentId ? this.spans.get(span.parentId) : undefined;
    const ctx = parent ? trace.setSpan(context.active(), parent) : context.active();
    this.spans.set(span.spanId, tracer.startSpan(span.spanData.type, {}, ctx));
  }
  async onSpanEnd(span: any) {
    const otel = this.spans.get(span.spanId);
    if (!otel) return;
    const d = span.spanData;
    otel.updateName(`${d.type} ${d.name ?? d.model ?? ''}`.trim());
    otel.setAttributes(attributes(d));
    if (span.error) otel.setStatus({ code: SpanStatusCode.ERROR, message: span.error.message });
    otel.end();
    this.spans.delete(span.spanId);
  }
  async shutdown() { await sdk.shutdown(); }
  async forceFlush() {}
}

setTracingDisabled(false);
setTraceProcessors([new OtelProcessor()]);

export function withIncomingTrace<T>(headers: Record<string, unknown>, fn: () => T): T {
  return context.with(propagation.extract(context.active(), headers), fn);
}
```

The env file `rhesis connect --otlp` wrote must be loaded before this file runs (for example
`import 'dotenv/config'` first).
