# Vikram

Vikram is the default agent in a CLI built with Pydantic AI and Pydantic AI Harness. It answers requests and can delegate coding work to the `coder` specialist. Use the terminal for an in-memory chat or the web console for saved conversations and scheduled prompts.

| To… | Start here |
| --- | --- |
| Install the CLI, send a request, or fix a startup error | [User guide](docs/user-guide.md) |
| Run the web console on a server and connect from a browser | [Server setup and SSH access](docs/user-guide.md#web-console-on-a-server) |
| Add an agent or tool, change the runtime, and run the tests | [Contribution guide](docs/contributing.md) |
| Pick up development from the latest verified state | [Project handoff](docs/handoff.md) |

## Run the CLI

With [uv](https://docs.astral.sh/uv/) installed, run the user-local installer from the checkout on macOS or Linux:

```sh
./install.sh
```

The installer uses the locked Python dependencies and puts `vikram` in `~/.local/bin` without overwriting another launcher. See the [user guide](docs/user-guide.md#install-vikram) for installing alongside an existing launcher or running from the checkout.

```sh
vikram                # Open full-screen chat with Vikram
vikram --agent coder  # Go directly to the coding specialist
vikram --plain        # Use the original stateless line prompt
```

Press Enter to send, Alt+Enter or F2 for a newline, and Esc or Ctrl+C to stop a turn. Use `/agent` to switch agents, `/new` to clear the chat, `/help` to see the keys, or Ctrl+Q to quit. Terminal chat history lasts for the current session. Vikram opens full screen when stdin and stdout are terminals and `TERM` differs from `dumb`. In other environments it uses the line prompt.

You can open the chat and switch agents without Ollama. For live replies, start Ollama locally and install the configured models: Vikram uses `gemma4:26b-a4b-it-qat` and `coder` uses `north-mini-code-1.0:q4_K_M`. The Ollama provider connects to `127.0.0.1:11434`.

Use `vikram agents` to list available agents or `vikram agents NAME` to inspect one without starting Ollama. To send one prompt without an interactive loop, use `vikram run "Plan a picnic for four."`.

## Run the web console

From the checkout, build the browser client with npm and Node.js 22.12 or newer, then start the combined web server and scheduler.

```sh
npm --prefix web ci
npm --prefix web run build
uv run --locked vikram web
```

Open <http://127.0.0.1:8765>. Start a named conversation with any installed agent or schedule a prompt for later. The server keeps history and schedules in SQLite. For remote access, use the [server setup and SSH tunnel](docs/user-guide.md#web-console-on-a-server).

AG-UI clients can stream replies from the same server. Send a `POST` to `/api/ag-ui` for Vikram or `/api/ag-ui/coder` for the coding specialist. [AG-UI request example](docs/user-guide.md#connect-an-ag-ui-client)

## Use skills

`vikram skills` lists the skills both bundled agents can load from `~/.agents/skills` and `~/.local/share/vikram/skills`. See [Skill libraries](docs/user-guide.md#skill-libraries) for layout and precedence.

## Add an agent

Create a TOML file in the [agent specs directory](src/vikram/agents/specs/). Every agent must declare both `provider` and `model` at the top level. If either is missing, startup stops and reports the file path and missing fields. For example, save the following as `editor.toml`.

```toml
name = "editor"
description = "Edit supplied text for clarity."
system_prompt = "Preserve the author's meaning and return the edited text."
provider = "ollama"
model = "gemma4:26b-a4b-it-qat"
allowed_tools = ["count_words"]
max_calls = 2

[model_settings]
temperature = 0.2
max_tokens = 512
```

Run `vikram agents` to see the new agent. By default Vikram can delegate to it, and `vikram --agent editor` selects it directly.

This gives the editor a callable word counter. To also let it ask the coder for help, add `"delegate_task"` to `allowed_tools` and set `delegates = ["coder"]` above the `[model_settings]` table. Run `vikram agents editor` to inspect its effective tools, delegates, model, and settings offline.

To use a separate directory with an installed CLI, copy the bundled specs into it and set `VIKRAM_AGENTS_DIR` to that directory. The [architecture guide](docs/architecture.md#agent-specifications) describes the fields and discovery rules.

## Use the CLI from another process

`vikram stdio` accepts one UTF-8 JSON request per input line and writes one JSON reply per output line. A web backend can start this command and use private pipes. The bundled console uses the history-aware session mode. A terminal can exercise the same interface.

```sh
printf '%s\n' '{"version":"1","prompt":"Help me plan a picnic."}' | vikram stdio
```

The architecture guide describes the wire format, how to add a specialist, and the decisions carried forward from the project retrospective. [Architecture and protocol](docs/architecture.md)

## Evaluate a harness or a model

The harness suite checks agent routing with one fixed model. The model suite compares answers to identical direct requests. List the cases or verify the evaluation runner offline from the repository root.

```sh
uv run --locked --group evals python -m evals list
uv run --locked --group evals python -m unittest evals.test_suites -v
```

See the [evaluation guide](evals/README.md) for comparison commands and the report format.

## Run the tests

The Python tests cover the agent runtime, CLI, terminal chat and web service. They run offline after dependency installation. The contributor guide also covers the client tests and how to build a wheel containing the UI. [Contributor guide](docs/contributing.md#build-and-package-the-web-console)

```sh
uv run --locked python -m unittest discover -s tests -v
```
