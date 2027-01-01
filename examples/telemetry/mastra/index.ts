// A Mastra agent with one tool, traced in Rhesis through Mastra's OpenTelemetry exporter.
import { randomUUID } from 'node:crypto';

import { Agent } from '@mastra/core/agent';
import { Mastra } from '@mastra/core/mastra';
import { SpanType } from '@mastra/core/observability';
import { createTool } from '@mastra/core/tools';
import { Observability } from '@mastra/observability';
import { OtelExporter } from '@mastra/otel-exporter';
import { z } from 'zod';

const apiKey = process.env.RHESIS_API_KEY;
if (!apiKey) throw new Error('Set RHESIS_API_KEY, in .env or in your shell.');

const baseUrl = (
  process.env.RHESIS_BASE_URL ?? 'http://localhost:8080'
).replace(/\/$/, '');
const projectId = process.env.RHESIS_PROJECT_ID;

const ORDERS: Record<string, string> = {
  'A-1001': 'shipped, arrives on Thursday',
  'A-1002': 'waiting for payment',
};

const orderStatus = createTool({
  id: 'order-status',
  description: 'Look up the status of an order by its id.',
  inputSchema: z.object({ orderId: z.string() }),
  outputSchema: z.object({ status: z.string() }),
  execute: async ({ orderId }) => ({
    status: ORDERS[orderId] ?? 'unknown order',
  }),
});

const supportAgent = new Agent({
  id: 'support-agent',
  name: 'Support Agent',
  instructions:
    'You help customers of a web shop. Look up orders with the tool. Be brief.',
  model: process.env.MASTRA_MODEL ?? 'openai/gpt-6-luna',
  tools: { orderStatus },
});

const rhesis = new OtelExporter({
  provider: {
    custom: {
      endpoint: `${baseUrl}/telemetry/v1/traces`,
      protocol: 'http/protobuf',
      headers: {
        Authorization: `Bearer ${apiKey}`,
        ...(projectId && { 'X-Project-Id': projectId }),
      },
    },
  },
  signals: { traces: true, logs: false },
  resourceAttributes: {
    'deployment.environment.name':
      process.env.RHESIS_ENVIRONMENT ?? 'development',
  },
});

const mastra = new Mastra({
  agents: { supportAgent },
  observability: new Observability({
    configs: {
      rhesis: {
        serviceName: 'mastra-example',
        // Mastra's internal steps. Leave this out to see them in the trace too.
        excludeSpanTypes: [
          SpanType.MODEL_GENERATION,
          SpanType.MODEL_STEP,
          SpanType.MODEL_CHUNK,
          SpanType.PROCESSOR_RUN,
        ],
        exporters: [rhesis],
      },
    },
  }),
});

const agent = mastra.getAgent('supportAgent');
// Turns that share a threadId become one conversation in Rhesis.
const threadId = randomUUID();
const messages: { role: 'user' | 'assistant'; content: string }[] = [];

for (const question of [
  'Where is my order A-1001?',
  'And what about A-1002?',
]) {
  messages.push({ role: 'user', content: question });
  const answer = await agent.generate(messages, {
    tracingOptions: { metadata: { threadId } },
  });
  messages.push({ role: 'assistant', content: answer.text });
  console.log(
    `User: ${question}\nAgent: ${answer.text}\nTrace: ${answer.traceId}\n`
  );
}

// Spans are sent in batches, so a short script has to send the last one before it exits.
// Flushing the exporter itself fails on a wrong key or address. Mastra's own flush does not.
await rhesis.flush();
