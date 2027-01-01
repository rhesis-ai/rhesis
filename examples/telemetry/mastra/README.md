# Mastra

A [Mastra](https://mastra.ai) agent in TypeScript, traced in Rhesis. Mastra exports OpenTelemetry traces itself, so this needs no Rhesis SDK, only Mastra's exporter pointed at [Rhesis's OTLP endpoint](https://docs.rhesis.ai/docs/tracing/otlp).

The example is a support agent with one tool. It answers two questions, and Rhesis shows them as one conversation.

## Run it

You need Node.js 22.18 or later, a running Rhesis and a Rhesis API key.

```bash
cd examples/telemetry/mastra
npm install
cp .env.example .env   # then fill in the keys
npm start
```

Open **Traces** in Rhesis, `http://localhost:3000/traces` for a local one. The trace appears after a few seconds.

## What you'll see

| Mastra | Rhesis span |
|---|---|
| Agent run | `ai.agent.invoke`, with the question and the answer |
| Model call | `ai.llm.invoke`, with messages, model, tokens and cost |
| Tool call | `ai.tool.invoke`, with arguments and result |

Anything else Mastra records arrives as `function.<name>`. The example leaves out Mastra's internal steps with `excludeSpanTypes`.

## Use it in your own app

Copy the exporter and the `observability` part of [`index.ts`](index.ts). Three things to know:

- **Conversations:** pass the same `threadId` in `tracingOptions.metadata` for every turn.
- **Short scripts:** flush the exporter before the process exits, or the last spans are lost. `mastra.observability.flush()` also works, but it doesn't report a wrong key or address.
- **Your own functions:** Mastra traces agents, models, tools and workflows. Code outside them needs its own span, see [Mastra's tracing docs](https://mastra.ai/docs/observability/tracing/overview).
