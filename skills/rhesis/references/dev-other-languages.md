# Agents not written in Python

1. Run `rhesis connect --otlp` in the agent's folder. It writes the agent's key plus
   `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_PROTOCOL`, `OTEL_EXPORTER_OTLP_HEADERS` and
   `OTEL_RESOURCE_ATTRIBUTES=deployment.environment=local-<checkout id>` to its env file. Load that file in
   the agent and turn on its OpenTelemetry GenAI instrumentation.
2. It also writes `rhesis_bridge.py` and prints how to start it. Serve it with `rhesis serve
   rhesis_bridge:chat` next to the agent's own server. The bridge is the `@endpoint` Rhesis
   calls. It posts `{"input", "session_id"}` to the
   agent's local HTTP server (`AGENT_URL`) with a `traceparent` header, so the agent's spans join
   the test's trace. Add `@probe` functions to the bridge.
3. Restart the agent's own server after every change to its code and before the next run. `rhesis run`
   and `rhesis serve` start the bridge, not the server, which would go on answering with the old code.
4. `rhesis check` says `traces_without_function` when spans arrive but no bridge is running.
5. After the first run, `rhesis trace` on a sample must show the agent's own spans (model calls,
   tool calls) under the bridge's span. If the summary warns `agent_steps_missing`, the export
   is not on yet.
6. With the export on, the agent sends its conversations to Rhesis whenever it starts with this env
   file, also outside a test. They hold what people wrote and what the tools returned. Tell the
   developer so, and that nothing reaches Rhesis when it starts without the `OTEL_*` settings.

## Turning on the export

Use the framework's OpenTelemetry instrumentation when it emits the GenAI conventions
(`gen_ai.operation.name` of `invoke_agent`, `chat`, `execute_tool`). When it has none, map the
framework's own spans. For the OpenAI Agents SDK in TypeScript, add this file, import it first
in the server, and run each request inside `withIncomingTrace(req.headers, ...)` so the spans
join the test's trace (`npm i @opentelemetry/api @opentelemetry/sdk-node
@opentelemetry/exporter-trace-otlp-proto`; remove any `setTracingDisabled(true)`, but only together with
this file: without its `setTraceProcessors` the SDK sends the conversations to OpenAI as well):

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
