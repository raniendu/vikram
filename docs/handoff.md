# Project handoff

**Snapshot, 2026-12-03.** Vikram now has two interactive clients. Terminal chat holds one conversation in memory. The web console runs the CLI on a server and persists named conversations and scheduled prompts in SQLite.

## Resume here

From this checkout, run `git status --short --branch` to identify existing work. Then list the team and inspect Vikram's resolved spec. These commands perform discovery without submitting a prompt.

```sh
uv sync --locked --group evals
uv run --locked vikram agents
uv run --locked vikram agents vikram
```

With the bundled specs, expect `vikram` to list `coder` as its delegate. Vikram uses `gemma4:26b-a4b-it-qat` and the coder uses `north-mini-code-1.0:q4_K_M`, both through Ollama. If your result differs, check `VIKRAM_AGENTS_DIR` for a custom team. [User guide](user-guide.md)

## What is in place

| Area | Current behavior |
| --- | --- |
| Agent team | Every top-level TOML file in the selected spec directory is discovered at startup. A spec supplies its prompt, provider, model, generation settings and tool grants. A missing provider or model anywhere stops startup with the spec path and missing fields. The catalog is cached for the life of the process. [Catalog](../src/vikram/agents/__init__.py) · [Bundled specs](../src/vikram/agents/specs/) |
| Execution | Vikram can use the Harness `delegate_task` tool. Both bundled agents can read skills and their references. The coder cannot delegate or run commands. Direct calls and handoffs use the selected agent's own model binding. A request and all its handoffs share a 120-second deadline and an eight-model-request budget. [Runtime](../src/vikram/runtime.py) · [Provider factory](../src/vikram/providers.py) |
| Terminal and automation | The CLI lists and inspects agents, runs one prompt, opens a full-screen chat, and serves ordered JSON lines over private pipes. Each ordinary `stdio` request starts with an empty history. [CLI](../src/vikram/cli.py) · [Protocol](architecture.md#private-json-lines) |
| Web console | `vikram web` serves one user's workspace on loopback. A worker sends interactive and scheduled prompts through `vikram stdio --session`. Each conversation belongs to one agent and keeps its own successful turn history. [Architecture](architecture.md#web-console) · [Server setup](user-guide.md#web-console-on-a-server) |
| Evaluations | The harness suite fixes the provider/model across candidates and their reachable delegates and grades observed tool returns. The model suite varies Ollama tags against the same direct prompts, settings, and grader. Each suite ships with two starter cases. [Eval commands, cases and reports](../evals/README.md) |

## Verify a checkout

- Run the Python unit and evaluation suites for changes to the runtime, CLI protocol or scheduler. These use temporary data and in-process models. [Commands and fixtures](contributing.md#validate-a-change)
- Build the browser bundle before creating release artifacts. Launch the installed wheel with `vikram web` and open a named session to check the packaged UI. [Build instructions](contributing.md#build-and-package-the-web-console)
- The console was exercised locally with Ollama, including a scheduled follow-up in a saved session. To repeat this on another host, create a session, send a prompt, then schedule a one-time follow-up targeting that session. Keep the service running and reopen the conversation after the due time. [Sessions and schedules](user-guide.md#sessions-schedules-and-usage)
