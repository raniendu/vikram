# Contributing to Vikram

## Set up a checkout

Use the checkout containing `src/vikram` and `evals`. From its root, install the locked project and evaluation dependencies. The project targets Python 3.12 or newer and pins 3.12 for local development.

```sh
uv sync --locked --group evals
uv run --locked vikram agents
uv run --locked --group evals python -m evals list
```

Install the Git hooks once per checkout. If `pre-commit` is already installed, skip the `uv tool install` step.

```sh
uv tool install pre-commit
pre-commit install
pre-commit run --all-files
```

The hooks run isort and Black on staged Python files and show diffs without modifying files. To apply the formatting across the project, run the pinned versions in this order, then stage the changes and rerun the checks:

```sh
uvx isort@8.0.1 src tests evals
uvx black@26.3.1 src tests evals
```

## Add a specialist

1. Copy the [coder spec](../src/vikram/agents/specs/coder.toml) to a new `.toml` file in the same directory. Give it a unique `name`, a description the coordinator can use to choose it, and a `system_prompt`.
2. Set the top-level `provider` and `model` explicitly. Today the provider must be `ollama`. Put generation settings such as `max_tokens` under `[model_settings]`. Each agent uses its declared model both as an entry point and as a delegate.
3. Choose the agent's tools. `allowed_tools = []` grants no registered function tools or delegation. The separate `skills` setting controls access to the skill libraries. To let it call the coder, set both `allowed_tools = ["delegate_task"]` and `delegates = ["coder"]` **above** the model settings table. Delegation routes must be acyclic.
4. Start a new CLI process and run `uv run --locked vikram agents`. Inspect both the new name and `vikram` with `uv run --locked vikram agents NAME`. The bundled coordinator automatically gains a route to each discovered specialist.

For an isolated experiment, set `VIKRAM_AGENTS_DIR` to a complete copy of the team's specs. The README includes a complete editor example. [Example spec](../README.md#add-an-agent) · [All fields and discovery rules](architecture.md#agent-specifications)

## Find the right change point

| Change | Where to work and what to preserve |
| --- | --- |
| Add a function tool | Register a typed, documented callable in [tools.py](../src/vikram/agents/tools.py). Grant it by name in each intended agent's `allowed_tools`. `count_words` is a small working example. |
| Change discovery, validation, or delegation | Update the [catalog](../src/vikram/agents/__init__.py). Keep errors actionable by including the offending spec path and fields. Preserve startup validation for the entire directory. |
| Change a command or its output | Keep argument handling and terminal I/O in [cli.py](../src/vikram/cli.py). Both `run` and `stdio` call the same async [runtime](../src/vikram/runtime.py). Keep human-readable diagnostics off the JSON-lines stdout stream. |
| Change the wire format | Update the typed [request and reply models](../src/vikram/protocol.py), the [protocol reference](architecture.md#private-json-lines), and the stream tests together. Existing clients send version `"1"`. |
| Introduce a provider later | Extend [ProviderName and the model factory](../src/vikram/providers.py), update provider-specific errors in the runtime, and exercise direct and delegated binding in tests. An agent changes model through its spec or code. |
| Extend evaluation coverage | Add routing cases in [harness.py](../evals/harness.py) or direct-answer cases in [models.py](../evals/models.py). Keep inputs and graders matched across candidates. [Evaluation design and report format](../evals/README.md) |

## Validate a change

Run the suite for the area you changed. Run both when a change touches shared code such as discovery, provider binding, or the runtime. Once dependencies are installed, these commands work offline.

```sh
uv run --offline --locked --group evals python -m unittest discover -s tests -v
uv run --offline --locked --group evals python -m unittest evals.test_suites -v
```

The first suite covers spec validation, tool grants, delegation and CLI behavior. The second checks matched model requests, actual handoffs, and unscored incomplete attempts. To reproduce a change in routing or tool use, follow the existing fixtures. They use a temporary spec directory, clear the cached catalog between configurations, substitute a Pydantic AI `FunctionModel` at `vikram.providers.model_for`, and disable live model requests. [Agent tests](../tests/test_agent_specs.py) · [CLI tests](../tests/test_cli.py) · [Evaluation tests](../evals/test_suites.py)

## Build and package the web console

The browser client lives in [web/src](../web/src/). The [Python service](../src/vikram/web/) serves the client, stores sessions in SQLite, and runs prompts through the CLI. The [web tests](../tests/test_web.py) exercise the service, schedule timing and session transport.

From the repository root, use npm with Node.js 22.12 or newer. Build the browser files before packaging Python so the wheel and source distribution contain the UI.

```sh
npm --prefix web ci
npm --prefix web run build
npm --prefix web run test:sites
uv build
```

The client build copies its output into `src/vikram/web/static/`. Git ignores that generated directory. Distribute the resulting wheel from `dist/` to run the server without a frontend build toolchain. [Wheel installation and remote access](user-guide.md#web-console-on-a-server)

During UI development, start `uv run --locked vikram web` on its default port after the first build. In a second terminal run `npm --prefix web run dev` and open the URL Vite prints. Vite reloads the client on edits and forwards `/api` requests to port 8765. Rebuild the client to test the Python-served version.
