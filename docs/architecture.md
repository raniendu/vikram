# Agent runtime and CLI protocol

The line prompt, `run`, default `stdio`, and harness evals call `vikram.runtime.run(request)`. This async function starts each request with an empty history and returns a typed reply. Terminal chat and the web console use `run_turn` to carry successful turns into follow-ups. At startup, the catalog binds each agent to the provider and model in its spec. Agent definitions also supply the prompts, model settings and allowed tools. The CLI owns argument parsing, standard streams, and exit codes.

## Full-screen chat

The CLI validates the catalog and selected agent before importing the Textual app. It opens the alternate screen only when stdin and stdout are terminals, `TERM` is not `dumb`, and the user did not pass `--plain`. The [user guide](user-guide.md#start-vikram) lists the keys, including Enter to send, Alt+Enter or F2 for a newline, Esc or Ctrl+C to stop, and Ctrl+Q to stop and quit. `run`, `stdio`, `agents`, and `skills` never open the TUI.

The app owns the display transcript and the current agent's in-memory model history separately. Its sole turn worker calls `runtime.run_turn` with a copy of the prior successful history, a synchronous event observer, and a fresh cancellation token. It shares the stateless executor, agent lifecycle, 120-second deadline, and eight-request budget including delegates. Only a successful, non-stopped turn replaces committed history. `/new`, changing agents, and quitting discard it; nothing is saved or silently truncated.

The event projector sends plain text from the entry agent's latest model response and pairs tool events by call ID. The final runtime output replaces the preview with one Markdown answer. Tool arguments, results, and thinking are not shown; Markdown cannot open links or load external resources. Warnings emitted under normal Python warning policy appear as turn notices. The transcript and its notices are not replayed to the model.

## How the agents cooperate

`vikram` is the default entry point and uses `gemma4:26b-a4b-it-qat`. When a request needs coding expertise, its Harness `delegate_task` tool can send `coder` a brief. The coder uses `north-mini-code-1.0:q4_K_M` in a fresh context and returns its answer to Vikram. Vikram uses its own model again to finish the reply. [Harness subagents](https://pydantic.dev/docs/ai/harness/subagents/)

### Agent specifications

Place one UTF-8 TOML file per agent directly in [the bundled specs directory](../src/vikram/agents/specs/). The harness reads every top-level `*.toml` file in filename order. Each discovered name is available for direct selection through the CLI, JSON lines and harness evals. The agent named `vikram` coordinates the team.

| Field | Purpose |
| --- | --- |
| `name` | Required, unique agent name used by the CLI, JSON-lines requests and harness evals. |
| `description` | Required summary shown by `vikram agents` and used by Vikram to choose a delegate. |
| `system_prompt` | Required system message passed to Pydantic AI. Triple-quoted TOML strings support multiple lines. |
| `provider` | Required. The supported inference provider is `ollama`. |
| `model` | Required. A nonblank Ollama model tag for direct and delegated calls. |
| `allowed_tools` | Tool names granted to this agent. An empty list grants none. For older specs that omit the field, the harness grants only `delegate_task` when there are delegate targets. |
| `skills` | Optional boolean. When true, load instructions and bundled text references from [trusted skill libraries](user-guide.md#skill-libraries), independently of `allowed_tools`. Defaults to false; both bundled specs opt in. |
| `delegates` | Optional list of names this agent can call directly. When omitted, Vikram can call all specialists and each specialist starts with an empty list. An explicit empty list disables delegation for that agent. |
| `max_calls` | Optional positive integer. Limits calls to this agent within a single parent agent run. Defaults to 2. |
| `model_settings.temperature` | Optional nonnegative sampling temperature. |
| `model_settings.max_tokens` | Optional positive output token limit per model response. The bundled specs omit it, leaving generation uncapped by token count under Ollama's default `num_predict = -1`. The context settings and request deadline still apply. |
| `model_settings.top_p` | Optional nucleus sampling probability from 0 to 1. |
| `model_settings.seed` | Optional integer sampling seed. |
| `model_settings.stop_sequences` | Optional list of strings that mark where generation should stop. |

Each spec selects exactly one provider and model. Agents may share a binding. Requests select an agent by name, and the catalog supplies that agent's preconfigured model, generation settings and tools at every level of delegation. The provider and model determine which generation settings they honor. Adding a cloud provider later requires a code change to the provider factory and a spec change for the agent that will use it. [Provider factory](../src/vikram/providers.py)

`count_words` counts whitespace-separated words in supplied text. `delegate_task` is the Harness tool and requires at least one resolved target to be available. An explicit list of delegates requires permission for `delegate_task` when `allowed_tools` is set. The catalog rejects unknown and repeated tool names. To make another function available, register its callable under its function name in [tools.py](../src/vikram/agents/tools.py) and grant it in the relevant spec.

For example, an editor can list a reviewer as a delegate, receive its findings, and return a single edited answer to Vikram. The catalog checks that every target exists, each direct route appears once, and the routes have no cycles. Pydantic AI Harness permits two successive handoffs under its default depth limit. Use `vikram agents NAME` to see that agent's resolved direct routes.

`VIKRAM_AGENTS_DIR` selects an alternate complete directory, which must contain a spec named `vikram`. Invalid TOML, unsupported fields or duplicate names produce a startup error identifying the file. The process loads one catalog for all requests. Start a new CLI or `stdio` process to pick up edits.

## Private JSON lines

A backend can start `vikram stdio` with an argument array and communicate over the child's stdin and stdout. The backend writes a JSON object followed by a newline and reads one complete line in reply. Completed replies identify the entry agent's provider and model. Responses arrive in input order and flush after each request. EOF ends the process. Each request starts with an empty history, including requests handled by the same process.

| Request field | Meaning |
| --- | --- |
| `version` | Required string `"1"`. |
| `prompt` | Required text containing at least one non-whitespace character. JSON-escape embedded newlines. |
| `agent` | Optional registered name. Defaults to `vikram`. |

Example request and illustrative reply, shown as separate lines in wire order.

```jsonl
{"version":"1","agent":"coder","prompt":"Write a Python function that doubles a number."}
{"version":"1","status":"completed","agent":"coder","provider":"ollama","model":"north-mini-code-1.0:q4_K_M","model_requests":1,"output":"def double(n):\n    return 2 * n"}
```

Malformed input, unsupported versions and extra fields return `invalid_request`. Other failure codes are `unknown_agent`, `model_error` and `run_failed`. A failed request leaves the process ready for the next line.

```json
{"version":"1","status":"failed","code":"unknown_agent","message":"Unknown agent 'editor'."}
```

`stdio` exits with 0 at normal EOF. Clients should read the status of each reply. The human-facing `run` command writes completed text to stdout and errors to stderr. A failed run exits with 1, invalid arguments with 2, and an interrupt with 130. If the child exits before a reply arrives, treat the request as interrupted.

## Decisions from the Vikram project retrospective

- **Execution and permissions.** All CLI entry points use one runtime for inference. The runtime connects to Ollama on the loopback endpoint. Each agent receives the supplied text and its resolved tool permissions. The top-level run has a 120-second deadline and a budget of eight model requests shared with its delegates. Record destination, data access and execution privileges separately if cloud providers or tools are introduced.
- **Evidence.** A completed reply identifies the entry agent, selected model and observed model request count. The count includes delegated calls. If a specialist later retrieves sources, carry the references through the handoff so a user can inspect the evidence behind a summary.
- **Interruption and sessions.** The version 1 `stdio` interface processes each request independently. Full-screen chat allows one active turn, preserves interrupted output for inspection, and excludes partial turns from subsequent inference. The web service owns the saved history passed to `stdio --session`.
- **Automation and evaluation.** Future watchers should advance their baseline only after successful retrieval and a typed outcome. For scheduled scripts, the retrospective proposed reviewing the exact script and pinned dependencies together before offline execution. For model comparisons, keep cases and grading fixed and record incomplete attempts separately. The current deterministic tests check routing and transport.

The source for these decisions is *Vikram Project Learnings*, November 27, 2026. The web console now adds persisted sessions and scheduling through an opt-in CLI transport. The harness evaluations exercise the CLI runtime, and the model evaluations use direct requests to isolate model behavior. [Evaluation guide](../evals/README.md)

## Web console

The same loopback service serves the compiled React client, JSON API, and single-worker queue. SQLite stores schedules, user-visible turns, and the private Pydantic AI message history for each session. Each scheduled occurrence and its next due time commit in one transaction. Prompt submission accepts a per-session idempotency key.

The worker starts the current Python interpreter with the fixed arguments `-m vikram.cli stdio --session`. It sends a JSON request through a private pipe, using the history read from that session's database row. The child calls the terminal UI's `run_turn` executor. Only successful replies replace model history. The browser receives transcript text and observed metadata. A process lock enforces one scheduler per data directory. A restart recovers queued work and marks interrupted runs as failed.

The default `stdio` command still uses its original stateless version 1 contract. The agents and skills views read the same catalog functions used by the corresponding CLI commands.
