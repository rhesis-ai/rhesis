# Rhesis Telemetry Examples

This folder contains practical examples demonstrating how to use OpenTelemetry tracing in the Rhesis SDK.

## Examples

### 1. Basic Usage (No Framework)
**File**: `basic_example.py`

Demonstrates:
- Using `@observe` decorator for tracing functions
- Semantic layer constants (`AIOperationType`)
- Custom span attributes
- Nested trace hierarchies
- **Rhesis handles LLM calls automatically with Gemini** (no OpenAI/Anthropic needed)
- HTTP-only observability (no WebSocket needed)

**Use Case**: When you want pure observability without external AI frameworks.

### 2. FastAPI Server (Production-like)
**File**: `fastapi_example.py`

Demonstrates:
- Real FastAPI application with traced endpoints
- HTTP API requests → OpenTelemetry traces
- Trace hierarchies from nested operations
- Health checks and chat endpoints
- **Production-ready patterns**

**Use Case**: When you want to see telemetry in a real API server context.

### 3. CrewAI Multi-Agent
**File**: `crewai_example.py`

Demonstrates (see [issue #1166](https://github.com/rhesis-ai/rhesis/issues/1166)):
- Multiple agents: **planner**, **researcher**, **writer**
- Task delegation and sequential orchestration (CrewAI `Task` + `context`)
- Nested trace hierarchy (pipeline → per-agent spans via `@observe` → LLM children)
- Agent-to-agent handoff visibility (`ai.agent.handoff` via `@observe`)
- LLM call telemetry (tokens, cost, latency) via `auto_instrument()`
- OpenAI or Gemini (set `CREWAI_MODEL` and the matching API key in `.env`)

**Use Case**: Debug CrewAI multi-agent workflows with per-agent spans, handoffs, and LLM cost/latency in Rhesis.

```bash
uv run --extra crewai crewai_example.py
# Traces: http://localhost:3000/traces
```

### 4. LangGraph Multi-Node Workflow
**File**: `langgraph_example.py`

Demonstrates:
- Multi-node LangGraph workflow with automatic tracing
- Token counts and cost attributes per LLM call
- Provider-agnostic instrumentation via LangChain callbacks

**Use Case**: When you orchestrate agents with LangGraph state machines.

### 5. Direct OpenAI / Anthropic Python SDK
**File**: `openai_sdk_example.py`

Demonstrates (see [issue #1832](https://github.com/rhesis-ai/rhesis/issues/1832)):
- **Direct** `openai` or `anthropic` SDK usage (no LangChain dependency in this extra)
- Chat completion with optional **function / tool** round-trip
- **Manual instrumentation** via `@observe`:
  - `ai.agent.invoke` — chat pipeline boundary
  - `ai.llm.invoke` — each SDK completion (prompt/completion tokens attached)
  - `ai.tool.invoke` — `lookup_observability_fact` when the model calls it
- `auto_instrument()` is called for consistency; native OpenAI/Anthropic SDK wrapping is in [#1083](https://github.com/rhesis-ai/rhesis/issues/1083)

**Use Case**: Teams that call provider SDKs directly and need token/latency visibility in Rhesis today.

```bash
# OpenAI (default)
uv run --extra openai-sdk openai_sdk_example.py

# Anthropic
OPENAI_SDK_PROVIDER=anthropic uv run --extra openai-sdk openai_sdk_example.py
# Traces: http://localhost:3000/traces
```

### 6. Pydantic AI Agent
**File**: `pydantic_ai_example.py`

Demonstrates (see [issue #1831](https://github.com/rhesis-ai/rhesis/issues/1831)):
- **Zero-config auto-instrumentation** via `auto_instrument()` — built on
  Pydantic AI's native OpenTelemetry instrumentation
- Agent runs (`ai.agent.invoke`), per-model-call LLM spans (`ai.llm.invoke`
  with tokens/messages), and tool executions (`ai.tool.invoke` with I/O events)
- Structured output (`ObservabilityBrief`) recorded as JSON
- Works with `run()`, `run_sync()`, and `run_stream()`
- OpenAI or Gemini (set `PYDANTIC_AI_MODEL` and the matching API key in `.env`)

**Use Case**: Trace Pydantic AI agents with structured outputs and tool calls, no code changes.

```bash
uv run --extra pydantic-ai pydantic_ai_example.py
# Traces: http://localhost:3000/traces
```

### 6b. Pydantic AI Multi-Agent Delegation
**File**: `pydantic_ai_multi_agent_example.py`

Demonstrates:
- A **coordinator** agent delegating to two **specialist** agents via tools
  (Pydantic AI's idiomatic delegation pattern)
- Synthesized **`ai.agent.handoff`** spans with `ai.agent.handoff.from` /
  `ai.agent.handoff.to`, connecting agents in the Rhesis Graph View
- Specialist runs nested under the coordinator's tool spans in the trace tree

**Use Case**: Observe multi-agent Pydantic AI systems with connected agent-to-agent edges.

```bash
uv run --extra pydantic-ai pydantic_ai_multi_agent_example.py
# Traces: http://localhost:3000/traces
```

### 7. LlamaIndex RAG
**File**: `llamaindex_example.py`

Demonstrates (see [issue #1828](https://github.com/rhesis-ai/rhesis/issues/1828)):
- In-memory **RAG** pipeline: index → **retrieve** → **synthesize**
- **Manual instrumentation** via `@observe`:
  - `ai.agent.invoke` — `llamaindex_rag_pipeline`
  - `ai.retrieval` — chunk lookup (`llamaindex` backend, top-k)
  - `ai.llm.invoke` — answer synthesis
- OpenAI or Gemini via `LLAMAINDEX_PROVIDER` and matching API key in `.env`
- `auto_instrument()` does not yet wrap LlamaIndex; [#1083](https://github.com/rhesis-ai/rhesis/issues/1083) tracks full auto-instrumentation

**Use Case**: Debug RAG pipelines with visible retrieval and synthesis spans in Rhesis.

```bash
uv run --extra llamaindex llamaindex_example.py
# Traces: http://localhost:3000/traces
```

### 8. LangChain Auto-Instrumentation
**File**: `langchain_example.py`

Demonstrates:
- Auto-instrumentation with `auto_instrument()`
- Automatic LLM and tool tracing via callbacks
- Zero-config observability
- Integration with existing LangChain code
- **Using Gemini via LangChain's Google Generative AI integration**

**Use Case**: When you're using LangChain and want automatic tracing without code changes.

### 9. Google ADK Multi-Agent

**File**: `google_adk_example.py`

Demonstrates:
- Auto-instrumentation with `auto_instrument("google_adk")`
- A router agent with two `sub_agents`, reached via ADK's `transfer_to_agent` tool
- Agent, model and tool spans with prompts, completions and token counts
- Connected `ai.agent.handoff` edges in the Graph View
- Two turns grouped into one conversation via `set_conversation_id`
- **Gemini via `GOOGLE_API_KEY`** (set `GOOGLE_ADK_MODEL` to change the model)

**Use Case**: Trace a Google ADK multi-agent application with no code changes.

```bash
uv run --extra google-adk google_adk_example.py
```

### 10. Haystack Pipelines and Agents
**File**: `haystack_example.py`

Demonstrates:
- Auto-instrumentation with `auto_instrument("haystack")`
- A RAG pipeline traced component by component: `ai.retrieval`, then `ai.llm.invoke` with model
  name and token usage
- An agent with a tool, producing `ai.agent.invoke` with per-step LLM and per-call tool spans
- Attaching your own session or test-run ids with `rhesis_invocation_context`
- Grouping several turns into one conversation trace with `RhesisTracing`

**Use Case**: When you build with Haystack and want the whole pipeline visible, not just the
entry point.

> `HAYSTACK_CONTENT_TRACING_ENABLED` must be `true` **before** haystack is imported. Haystack
> reads it once at import time, so setting it afterwards has no effect and spans carry no
> prompts or completions. The example sets it at the top of the file for that reason.

### 11. End-User Feedback as Annotations
**File**: `annotate_feedback.py`

Demonstrates:
- Returning the OTEL trace id alongside an answer
- Recording a user's thumbs-down as an annotation with `annotate_trace`
- Retrying while the trace is still being ingested

**Use Case**: When users rate answers in your app and you want those ratings to override the
automated verdict on the trace.

### 12. Remote Streamable HTTP MCP Client
**File**: `mcp_streamable_http_example.py`

Demonstrates:
- Full MCP Streamable HTTP JSON-RPC 2.0 handshake (`initialize` → `notifications/initialized` → `tools/list` → `tools/call`) with `MCP-Protocol-Version` and `Mcp-Session-Id` headers
- Nested Rhesis spans via `@observe` (`ai.agent.invoke` → `ai.retrieval` / `ai.tool.invoke`)
- Read-only tool allowlist enforcement before remote tool execution
- Built-in `--mock` offline server for zero-network smoke tests, or live testing against a public read-only MCP endpoint such as `https://api.battle.training/mcp`

**Use Case**: Trace and audit external Model Context Protocol (MCP) tool discovery and calls in Rhesis without extra framework dependencies.

```bash
# Offline smoke test with built-in mock MCP server (run from repo root)
python3 examples/telemetry/mcp_streamable_http_example.py --mock

# Live read-only MCP endpoint example (run from repo root)
uv run examples/telemetry/mcp_streamable_http_example.py \
  --url https://api.battle.training/mcp \
  --tool get_ladder \
  --args '{"ladder_id": "s3-standard"}'
```

## Prerequisites

This project uses `uv` for package management. Install it first:

```bash
# Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Note**: Dependencies are managed via `pyproject.toml` in this directory. The local development SDK (`../../sdk`) is automatically used.

No external LLM SDKs needed for the basic example! Rhesis handles LLM calls using Gemini by default.

## Installing Dependencies (Optional)

If you want to install dependencies explicitly instead of letting `uv run` handle it:

```bash
cd examples/telemetry

# Install base dependencies
uv sync

# Install with LangChain support
uv sync --extra langchain

# Install with direct OpenAI/Anthropic SDK support
uv sync --extra openai-sdk

# Install with Pydantic AI support
uv sync --extra pydantic-ai

# Install with LlamaIndex RAG support
uv sync --extra llamaindex

# Install with CrewAI support
uv sync --extra crewai

# Install with Google ADK support
uv sync --extra google-adk

# Install with Haystack support
uv sync --extra haystack
```

**`crewai` and `google-adk` cannot be installed together.** CrewAI pins `google-genai` below the
version Google ADK requires, so there is no set of versions that satisfies both. Install whichever
one the example you are running needs. `pyproject.toml` declares this to `uv` under
`[tool.uv] conflicts`, but that key is uv-specific. A resolver that ignores it, such as `pip`, will
not report a conflict; it backtracks to an old CrewAI that predates the patched `json-repair`, which
is what `uv` itself did before the `conflicts` entry was added.

## Prerequisites - Start the Backend

**Before running examples**, make sure the Rhesis backend is running:

```bash
# From the project root
docker compose up -d

# Check backend is running
curl http://localhost:8080/health
```

The backend receives traces on `POST /telemetry/traces`.

## Configuration

Set your environment variables:

```bash
# Required: Rhesis API key. Traces go to the project the key belongs to.
export RHESIS_API_KEY="your-api-key"

# LangChain / LlamaIndex (gemini): Google API key
export GOOGLE_API_KEY="your-gemini-api-key"

# OpenAI SDK example (default provider), Pydantic AI, or LlamaIndex with OpenAI
export OPENAI_API_KEY="your-openai-api-key"
```

**Important**:
- All examples require `RHESIS_API_KEY` to send traces. `RHESIS_PROJECT_ID` is optional. If set,
  it must match the key's project
- Make sure your **backend is running** (default: `http://localhost:8080`)
- The LangChain example also requires `GOOGLE_API_KEY` for Gemini access
- Without backend, traces are created locally but not sent anywhere

Or configure in code:

```python
from rhesis.sdk import RhesisClient

client = RhesisClient(
    api_key="your-api-key",
    environment="development",
)
```

## Running the Examples

```bash
cd examples/telemetry

# Basic example (no frameworks)
uv run basic_example.py

# FastAPI server (production-like)
uv run --extra fastapi fastapi_example.py
# Then test with:
# curl http://localhost:8000/chat -X POST -H "Content-Type: application/json" \
#   -d '{"input": "What is the weather like?", "session_id": "test-123"}'

# Direct OpenAI / Anthropic SDK example (manual @observe)
uv run --extra openai-sdk openai_sdk_example.py

# Pydantic AI example (manual @observe instrumentation)
uv run --extra pydantic-ai pydantic_ai_example.py

# LlamaIndex RAG example (manual @observe)
uv run --extra llamaindex llamaindex_example.py

# LangChain example (auto-instrumentation)
uv run --extra langchain langchain_example.py

# Google ADK example (auto-instrumentation)
uv run --extra google-adk google_adk_example.py

# CrewAI multi-agent example
uv run --extra crewai crewai_example.py

# LangGraph workflow example
uv run --extra langgraph langgraph_example.py

# Haystack pipeline + agent + conversation example
uv run --extra haystack haystack_example.py

# End-user feedback recorded as an annotation
uv run annotate_feedback.py
```

**How it works**: `uv run` automatically:
- Reads `pyproject.toml` in this directory
- Installs the local SDK from `../../sdk`
- Creates an isolated environment
- Installs all dependencies
- Runs the script

On first run, it will install dependencies (may take a minute). Subsequent runs are instant!

### Testing the FastAPI Example

Once the FastAPI server is running, test the endpoints:

```bash
# Health check (simple traced request)
curl http://localhost:8000/health

# Chat endpoint (complex trace hierarchy)
curl http://localhost:8000/chat \
  -X POST \
  -H "Content-Type: application/json" \
  -d '{
    "input": "What is the weather like today?",
    "session_id": "demo-session-123",
    "temperature": 0.7
  }'

# API documentation (interactive)
open http://localhost:8000/docs
```

**What you'll see in traces:**
- `function.chat_endpoint` (root span from @observe on the endpoint)
  - `ai.retrieval` (fetch_user_context)
  - `ai.tool.invoke` (check_weather)
  - `ai.llm.invoke` (call_llm)

## What You'll See

### In the Backend Dashboard
After running the examples, traces will appear in your Rhesis dashboard:
- **Span hierarchy** showing function calls and nesting
- **Timing information** for each operation (latency, duration)
- **LLM usage** (model, tokens, prompts, completions)
- **Tool invocations** with inputs/outputs
- **Custom attributes** (temperature, model, session_id)
- **HTTP context** (for FastAPI: method, path, status code)

### In the Console
The examples print:
- Function execution results
- Trace IDs for debugging
- Span information
- Request/response details (FastAPI example)

### FastAPI Example Benefits
The FastAPI example shows **production-ready patterns**:
- ✅ Real HTTP API with traced endpoints
- ✅ Automatic request context in spans
- ✅ Error handling with traced exceptions
- ✅ Health checks (with minimal overhead)
- ✅ Interactive API docs at `/docs`
- ✅ Realistic nested operations (context → weather → LLM)

## Architecture

### Trace Flow

```
┌─────────────────────────────────┐
│ Your Application                │
│  @observe() decorator           │
└────────────┬────────────────────┘
             │
             ▼ (OpenTelemetry)
┌─────────────────────────────────┐
│ BatchSpanProcessor              │
│  - Collects spans in memory     │
│  - Batches every 5 seconds      │
└────────────┬────────────────────┘
             │
             ▼ HTTP POST
┌─────────────────────────────────┐
│ Rhesis Backend                  │
│  POST /telemetry/traces         │
│  - Validates spans              │
│  - Stores in PostgreSQL         │
│  - Available in dashboard       │
└─────────────────────────────────┘
```

### Decorator Overview

| Feature | `@observe` |
|---------|------------|
| **Tracing** | ✅ Yes |
| **WebSocket** | ❌ No |
| **HTTP (traces)** | ✅ Yes |
| **Backend Required** | ❌ No |
| **Use Case** | Any function you want to trace |

## Key Concepts

### 1. Semantic Layer

Always use constants from `AIOperationType`:

```python
from rhesis.telemetry.schemas import AIOperationType

@observe(span_name=AIOperationType.LLM_INVOKE)  # ✅ Good
# Not: @observe(span_name="ai.llm.invoke")      # ❌ Bad
```

Available constants:
- `AIOperationType.LLM_INVOKE` - LLM calls
- `AIOperationType.TOOL_INVOKE` - Tool/function calls
- `AIOperationType.RETRIEVAL` - Vector search/RAG
- `AIOperationType.EMBEDDING_GENERATE` - Embedding creation

### 2. Span Attributes

Add rich context to your spans:

```python
@observe(
    span_name=AIOperationType.LLM_INVOKE,
    model="gpt-4",
    temperature=0.7,
    max_tokens=150
)
def call_llm(prompt: str) -> str:
    return openai.chat.completions.create(...)
```

### 3. Auto-Instrumentation

For frameworks like LangChain, use auto-instrumentation:

```python
from rhesis.sdk.telemetry import auto_instrument

# Automatically trace all LangChain operations
auto_instrument()

# Now your existing LangChain code is traced!
chain = LLMChain(llm=ChatOpenAI(), prompt=prompt)
result = chain.run("What is AI?")
```

### 4. Batching

Spans are batched and sent every 5 seconds:
- **Max queue**: 2048 spans
- **Max batch**: 512 spans per request
- **Interval**: 5 seconds

This means traces may appear with a slight delay.

## Best Practices

### 1. Use `@observe` for Any Function You Want to Trace

```python
@observe(span_name=AIOperationType.LLM_INVOKE)
def call_llm(prompt: str) -> str:
    """Traced LLM call."""
    return llm.generate(prompt)

@observe(span_name=AIOperationType.TOOL_INVOKE)
def fetch_data(query: str) -> dict:
    """Traced tool invocation."""
    return database.query(query)
```

### 2. Create Trace Hierarchies

```python
@observe()  # Root span
def process_request(input: str) -> dict:
    """Parent function creates root span."""
    context = fetch_data(input)  # Child span
    response = call_llm(input)    # Child span
    return {"response": response, "context": context}
```

### 3. Add Rich Attributes

```python
@observe(
    span_name=AIOperationType.LLM_INVOKE,
    model="gpt-4-turbo",
    temperature=0.7,
    max_tokens=500,
    user_id="user-123",
    conversation_id="conv-456"
)
def call_llm_with_context(prompt: str, user_id: str) -> str:
    return openai.chat.completions.create(...)
```

### 4. Use Auto-Instrumentation for Frameworks

```python
# At the start of your application
from rhesis.sdk.telemetry import auto_instrument

auto_instrument()  # Automatically traces LangChain, LangGraph, etc.

# Now all framework operations are traced automatically
```

## Troubleshooting

### Traces Not Appearing

1. **Wait 5 seconds** - Spans are batched
2. **Check backend connectivity** - `curl http://localhost:8080/telemetry/traces`
3. **Enable debug logging**:
   ```python
   import logging
   logging.basicConfig(level=logging.DEBUG)
   ```
4. **Verify span names** - Use `AIOperationType` constants

### Connection Issues

- `@observe` only needs HTTP connection to backend
- Ensure backend is running (default: `http://localhost:8080`)
- Check `POST /telemetry/traces` endpoint is accessible

### High Memory Usage

Reduce batching configuration:
```python
from opentelemetry.sdk.trace.export import BatchSpanProcessor

span_processor = BatchSpanProcessor(
    exporter,
    max_queue_size=512,         # Reduced from 2048
    schedule_delay_millis=2000, # Export every 2s instead of 5s
)
```

## Learn More

- **[Semantic Layer](../../playground/telemetry/SEMANTIC_LAYER.md)** - AI conventions and constants
- **[How Telemetry Works](../../playground/telemetry/HOW_TELEMETRY_WORKS.md)** - Technical architecture
- **[SDK Usage Guide](../../playground/telemetry/SDK_USAGE_GUIDE.md)** - Complete developer guide
- **[WP4 Auto-Instrumentation](../../playground/telemetry/WP4_AUTO_INSTRUMENTATION.md)** - Implementation details

## Support

For questions or issues:
1. Check the documentation links above
2. Review the examples in this folder
3. Enable debug logging to see trace export details
