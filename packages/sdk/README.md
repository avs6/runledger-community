# runledger-sdk

Python SDK for instrumenting OpenAI, Anthropic Claude, LangChain, and LangGraph agents with RunLedger — billing-grade observability, budget enforcement, and analytics.

## Installation

Not yet published to PyPI. Install from the repo:

```bash
# from a local clone
pip install -e "/path/to/runledger/packages/sdk[all]"

# or directly from GitHub
pip install "runledger-sdk[all] @ git+https://github.com/avs6/runledger-community#subdirectory=packages/sdk"
```

Available extras:

| Extra | Installs |
|-------|----------|
| `openai` | `openai>=1.0.0` |
| `anthropic` | `anthropic>=0.25.0` |
| `langchain` | `langchain-core>=0.3.0` |
| `langgraph` | `langchain-core>=0.3.0` + `langgraph>=0.2.0` |
| `all` | everything above + CLI |

## Quick start

### OpenAI (2 lines)

```python
from runledger_sdk import RunLedger
import openai

rl = RunLedger(api_key="rl_dev_...")  # or set RUNLEDGER_API_KEY env var
rl.instrument()  # wraps openai.OpenAI + AsyncOpenAI

client = openai.OpenAI()

with rl.context(end_user_id="u_123", feature_tag="support-chat") as run_id:
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Hello!"}],
    )

rl.shutdown()  # flush before process exits
```

### Anthropic Claude (2 lines)

```python
from runledger_sdk import RunLedger
import anthropic

rl = RunLedger(api_key="rl_dev_...")
rl.instrument_anthropic()  # patches anthropic.Anthropic + AsyncAnthropic

client = anthropic.Anthropic()

with rl.context(end_user_id="u_123", feature_tag="support-chat") as run_id:
    message = client.messages.create(
        model="claude-3-5-sonnet-20241022",
        max_tokens=256,
        messages=[{"role": "user", "content": "What is 2+2?"}],
    )
    print(message.content[0].text)

rl.shutdown()
```

Streaming and `AsyncAnthropic` are both supported. Token counts are captured from `usage.input_tokens` / `usage.output_tokens` on the response, or from the `message_start` / `message_delta` events when streaming.

### Streaming

With `stream=True`, `create` returns the provider SDK's own `Stream` / `AsyncStream`
(iteration, `with` blocks and `close()` behave as without RunLedger). The model call is
recorded once, when the stream ends:

| How the stream ends | Recorded as |
|---|---|
| Read to the end | `success`, with tokens and the response text |
| Raises mid-stream | `error` with the exception type; the exception still reaches your code |
| `close()`d, or left by a `with` block, before the end | `error` with `error_type: "AbortError"` |

For OpenAI, token counts need `stream_options={"include_usage": True}` (usage arrives on
the final chunk). Usage already received before a failure or early close is still
recorded. `tool_enforcement=True` checks complete responses only, not streams.

### LangChain

```python
from runledger_sdk import RunLedger
from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser

rl = RunLedger(api_key="rl_dev_...")

chain = (
    ChatPromptTemplate.from_template("Explain {topic} in one sentence.")
    | ChatOpenAI(model="gpt-4o-mini")
    | StrOutputParser()
)

handler = rl.callback_handler()

with rl.context(end_user_id="u_456", feature_tag="explainer") as run_id:
    result = chain.invoke(
        {"topic": "gradient descent"}, config={"callbacks": [handler]}
    )

rl.shutdown()
```

> If you also call `rl.instrument()`, pass `track_llm_cost=False` to the handler to avoid double-counting.

### LangGraph

```python
from runledger_sdk import RunLedger
from runledger_sdk.langgraph import instrument_graph

rl = RunLedger(api_key="rl_dev_...")

graph = builder.compile()
instrumented = instrument_graph(graph, rl._get_sync_transport())

with rl.context(end_user_id="u_789", feature_tag="qa-agent") as run_id:
    result = instrumented.invoke({"question": "What is 2+2?"})

rl.shutdown()
```

## Workflows

Attribute every call of a function to a RunLedger workflow (its id, feature tag or name).
Each call is one run; exceptions are recorded as failed runs and re-raised. Works on sync
and async functions.

```python
@rl.workflow("support-triage", agent="triage-bot")
def triage(ticket): ...

# With a registered agent id, the agent preflight (status, monthly envelope) runs
# first and RunLedgerBudgetExceededError is raised when it refuses.
@rl.workflow("support-triage", agent_id="...")
async def triage_async(ticket): ...
```

`rl.task(name, workflow=..., agent=...)` does the same as a context manager.

## Context propagation

```python
# Nest as many LLM calls as you like — all get tagged with the same run_id
with rl.context(
    end_user_id="u_123",
    session_id="sess_abc",
    feature_tag="checkout-assistant",
    deployment_version="v2.1",
) as run_id:
    # every provider call in this block is tracked under run_id
    pass
```

Context vars propagate through threads and asyncio tasks automatically.

## Quality scores

```python
with rl.context(feature_tag="support-chat") as run_id:
    resp = client.chat.completions.create(...)
    rl.score("helpfulness", 0.9, label="good", source="human")
    rl.score("relevance", 0.8, confidence=0.95)
```

## Prompt management

```python
rendered = rl.get_prompt(
    "support-agent",
    environment="production",
    variables={"user_name": "Alice", "company": "Acme"},
)
# rendered["content"]  → rendered template string
# rendered["version"]  → version number (for linking runs to prompt versions)
# rendered["model_hint"] → suggested model from the prompt registry
```

Prompts are cached for 60 seconds per process — safe to call on every request.

## Budget enforcement

```python
rl = RunLedger(api_key="rl_dev_...", budget_check=True)
rl.instrument()

try:
    with rl.context(end_user_id="u_123") as run_id:
        resp = client.chat.completions.create(...)
except RunLedgerBudgetExceededError as e:
    print(f"Blocked: {e}")
```

## Shared agent helper

Use the shared helper when a published skill, wrapper script, or local bridge needs
explicit task telemetry plus budget or policy checks:

```python
from runledger_sdk import RunLedger

rl = RunLedger(api_key="rl_dev_...")
run_id = rl.record_run_start(feature_tag="codex-task", intent="code_generation")
decision = rl.check_policy(tool_name="shell_command", dry_run=True)
rl.record_tool_call(run_id=run_id, tool_name="shell_command", tool_type="privileged")
rl.record_outcome(run_id=run_id, outcome_type="completed", success=True)
rl.shutdown()
```

The canonical MCP tool list for published skills is also exported:

```python
from runledger_sdk import published_skill_tool_names

print(published_skill_tool_names())
```

## MCP bridge for stdio-only clients

Some IDEs and desktop agents can only launch local stdio MCP servers. `runledger
mcp-bridge` is one: it forwards each JSON-RPC message to RunLedger's streamable-HTTP
endpoint (`<base-url>/mcp/`) with your workspace key and writes the replies to stdout.

```json
{
  "mcpServers": {
    "runledger": {
      "command": "runledger",
      "args": ["mcp-bridge"],
      "env": {
        "RUNLEDGER_BASE_URL": "http://localhost:8201",
        "RUNLEDGER_API_KEY": "rl_live_..."
      }
    }
  }
}
```

When RunLedger runs on another machine, add `--host-header localhost:8201` (or
`RUNLEDGER_MCP_HOST_HEADER`): the MCP server accepts only localhost Host headers.

## Local / offline mode

```python
rl = RunLedger(local=True)  # prints events to stdout, no HTTP calls
```

## Configuration

| Parameter | Env var | Default |
|-----------|---------|---------|
| `api_key` | `RUNLEDGER_API_KEY` | required |
| `base_url` | `RUNLEDGER_BASE_URL` | `http://localhost:8201` |
| `local` | `RUNLEDGER_LOCAL` | `False` |
| `budget_check` | — | `False` |
| `privacy_mode` | — | `metadata_only` |

Privacy modes: `metadata_only` (default) · `errors_only` · `sampled` · `full`
