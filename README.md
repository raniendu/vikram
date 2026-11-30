# Vikram

Vikram is the default agent in a CLI built with Pydantic AI and Pydantic AI Harness. It answers requests and can ask the `planner` specialist for a plan. Each invocation starts a fresh conversation.

| To… | Start here |
| --- | --- |
| Install the CLI, send a request, or fix a startup error | [User guide](docs/user-guide.md) |
| Add an agent or tool, change the runtime, and run the tests | [Contribution guide](docs/contributing.md) |
| Pick up development from the latest verified state | [Project handoff](docs/handoff.md) |

## Run the CLI

Install Python 3.12 or newer and uv. From the repository root, install the locked dependencies and list the team. These commands work without a model server.

```sh
uv sync --locked
uv run --locked vikram agents
uv run --locked vikram agents vikram
```

For live replies, start Ollama on this machine and install the model named in the agent's spec. Both bundled agents use `gemma4:e4b-it-qat`. Each agent keeps its own provider and model during direct calls and handoffs. To change a binding, edit the TOML spec and start a new process.

```sh
uv run vikram run "Ask the planner for a two-step plan to organize my bookshelf."
uv run vikram run --agent planner "Plan a picnic for four."
```

The first command lets Vikram delegate and summarize the answer. The second addresses the planner directly. The Ollama provider connects to `127.0.0.1:11434`.

## Add an agent

Create a TOML file in the [agent specs directory](src/vikram/agents/specs/). Every agent must declare both `provider` and `model` at the top level. If either is missing, startup stops and reports the file path and missing fields. For example, save the following as `editor.toml`.

```toml
name = "editor"
description = "Edit supplied text for clarity."
system_prompt = "Preserve the author's meaning and return the edited text."
provider = "ollama"
model = "gemma4:e4b-it-qat"
allowed_tools = ["count_words"]
max_calls = 2

[model_settings]
temperature = 0.2
max_tokens = 512
```

Run `uv run vikram agents` to see the new agent. By default Vikram can delegate to it, and `vikram run --agent editor` selects it directly.

This gives the editor a callable word counter. To also let it ask the planner for help, add `"delegate_task"` to `allowed_tools` and set `delegates = ["planner"]` above the `[model_settings]` table. Run `uv run vikram agents editor` to inspect its effective tools, delegates, model, and settings offline.

To use a separate directory with an installed CLI, copy the bundled specs into it and set `VIKRAM_AGENTS_DIR` to that directory. The [architecture guide](docs/architecture.md#agent-specifications) describes the fields and discovery rules.

## Use the CLI from another process

`vikram stdio` accepts one UTF-8 JSON request per input line and writes one JSON reply per output line. A future web backend can start this command and use private pipes. A terminal can exercise the same interface.

```sh
printf '%s\n' '{"version":"1","prompt":"Help me plan a picnic."}' | uv run vikram stdio
```

The architecture guide describes the wire format, how to add a specialist, and the decisions carried forward from the project retrospective. [Architecture and protocol](docs/architecture.md)

## Evaluate a harness or a model

The harness suite checks agent routing with one fixed model. The model suite compares answers to identical direct requests. List the cases or verify the evaluation runner offline from the repository root.

```sh
uv run --locked --group evals python -m evals list
uv run --locked --group evals python -m unittest evals.test_suites -v
```

See the [evaluation guide](evals/README.md) for comparison commands and the report format.

## Check the scaffold

The tests exercise a complete planner handoff and the CLI protocol with an in-process model. They run offline after dependency installation.

```sh
uv run --locked python -m unittest discover -s tests -v
uv build
```
