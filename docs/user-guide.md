# Running Vikram

## Install Vikram

From the checkout on macOS or Linux, run `./install.sh` with uv on your PATH. It installs a non-editable copy using the lockfile in `~/.local/share/vikram/cli-env` (under `$XDG_DATA_HOME` when set). uv may download Python 3.12 and any uncached dependencies. The installer creates the Vikram skill library and links the `vikram` command in `~/.local/bin`; add that directory to PATH if needed. Rerun the installer to update the same installation without overwriting its skills.

If the installer finds another `vikram` launcher, it leaves it alone. To install alongside it, select a separate bin directory:

```sh
VIKRAM_BIN_DIR="$HOME/.local/vikram-cli/bin" ./install.sh
"$HOME/.local/vikram-cli/bin/vikram" --help
```

For development, use `uv sync --locked` and activate the checkout with `source .venv/bin/activate` instead.

## Start Vikram

`vikram` opens full-screen chat with the Vikram agent. Use `vikram --agent coder` to start with the coding specialist. You can open the app, read help, or switch agents without Ollama. The header shows the agent and its model; narrow terminals show only the agent. The transcript shows streamed text and tool status. The footer shows elapsed time while a turn runs and the model request count when it completes.

| Key | Action |
| --- | --- |
| Enter | Send the composer contents. Blank prompts are ignored. |
| Alt+Enter or F2 | Insert a newline. Use F2 if your terminal does not report Alt+Enter separately. Pasting multiple lines never sends them. |
| Tab | Move between the composer and transcript. Use the arrow keys or Page Up/Down to scroll; End follows the latest output again. |
| Esc or Ctrl+C | Stop the current turn. Esc closes an open dialog first. |
| Ctrl+D | Quit when idle with an empty composer. |
| Ctrl+Q | Quit from any screen, waiting for an active turn to stop first. |
| F1 | Open keyboard help. |

Enter `/help`, `/agent`, `/new`, or `/exit` on its own to show help, choose an agent, reset the chat, or quit. Other text goes to the agent. A reset or agent change asks before discarding a nonempty chat. Only successful turns become context for follow-ups. Stopped or failed turns keep their partial output and put the prompt back in the composer so you can edit and resend it. One turn runs at a time. Chats last until you reset, switch agents, or quit. Nothing is saved, and history is not trimmed automatically. Use `/new` if the chat reaches the model's context limit.

Full screen requires both stdin and stdout to be terminals and `TERM` not to be `dumb`. Use `vikram --plain` to force the original line prompt. In that mode, or when full screen is unavailable, each line is an independent request. Type `/exit` or send EOF to quit. `--plain` is not a subcommand option. `run`, `stdio`, `agents`, and `skills` do not enter full screen and keep their existing behavior.

## Discover and inspect agents

`vikram agents` only lists the team. It is not required to start Vikram and works with Ollama stopped or busy. With the bundled specs, it prints:

```text
vikram (default)  Answer requests and coordinate specialists.
coder  Write, review, and debug code.
```

To see which model, tools, and delegates an agent will use, inspect its name. The result is JSON. For example, Vikram lists `coder` under `delegates` and `delegate_task` under `allowed_tools`.

```sh
vikram agents vikram
```

## Get a live reply

When you are ready for inference, run Ollama locally. The CLI connects to `http://127.0.0.1:11434/v1`. If the Ollama app or service is already running, use that instance. Otherwise, start the installed server in a separate terminal with `ollama serve`. Run `ollama list` to check that the model tags in the bundled specs are available: `gemma4:26b-a4b-it-qat` for Vikram and `north-mini-code-1.0:q4_K_M` for the coder. A delegated request uses both models.

To send a single prompt and exit rather than opening an interactive prompt, use `run`:

```sh
vikram run "Ask the coder to write a Python function that doubles a number."
vikram run --agent coder "Write a Python function that doubles a number."
```

The first request goes to Vikram, who can delegate to the coder. The second goes straight to the coder. A successful command prints the answer to stdout and exits with 0. Run `vikram --help` or `vikram run --help` to see the available options without starting Ollama.

## Skill libraries

Both bundled agents discover `SKILL.md` packages in these directories. The first valid skill wins when the same name is present in both places:

1. `~/.local/share/vikram/skills/<skill>/SKILL.md` (or `$XDG_DATA_HOME/vikram/skills/<skill>/SKILL.md`)
2. `~/.agents/skills/<skill>/SKILL.md`

Add a trusted skill by copying its whole directory into either library. Run `vikram skills` to inspect which skills the agents can load, then mention a skill by name in a prompt or ask for work matching its description. Skills are discovered each run; instructions and references are read on demand. Skill files cannot grant the agents shell access or execute bundled scripts. Only install skills whose instructions you trust. The CLI does not automatically load skills from the working directory.

Custom agent specs can opt into the same libraries with `skills = true`.

## Use your own agent specs

To try a different Ollama model tag for one agent, copy the bundled specs into a new directory. Run these commands from the checkout.

```sh
mkdir my-agent-specs
cp src/vikram/agents/specs/*.toml my-agent-specs/
export VIKRAM_AGENTS_DIR="$PWD/my-agent-specs"
```

Edit the top-level `model` in the relevant file and keep `provider = "ollama"`. Run `vikram agents vikram` (or substitute the agent you edited) to verify the binding before inference. The directory supplies the entire team and must include an agent named `vikram`. Each agent keeps its own binding when another agent calls it. Restart any open `stdio` process after editing its specs. Run `unset VIKRAM_AGENTS_DIR` to return to the bundled team. [Agent spec reference](architecture.md#agent-specifications)

## Call the CLI from another process

Start `vikram stdio`. Write one UTF-8 JSON object and a newline per request, then read one reply line. The default agent is `vikram`. To address the coder, send this line when Ollama is available.

```jsonl
{"version":"1","agent":"coder","prompt":"Write a Python function that doubles a number."}
```

You can check the pipe offline with a request missing its required prompt.

```sh
printf '%s\n' '{"version":"1"}' | vikram stdio
```

```jsonl
{"version":"1","status":"failed","code":"invalid_request","message":"prompt: Field required"}
```

Read `status` for each request. A completed reply includes `output`, the entry agent, its provider and model, and the total model request count. A failed reply includes a code and message. The process continues after a failed request and exits with 0 at normal EOF. [Protocol reference](architecture.md#private-json-lines)

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| Startup exits with 2 and names a TOML file | Fix the listed fields in that file, then run `vikram agents` again. Every spec needs an explicit top-level `provider` and nonblank `model`, including agents you did not select. |
| The requested agent is unknown or a new spec is missing | Run `vikram agents` to see the discovered names. Check the `name` inside the spec and the directory selected by `VIKRAM_AGENTS_DIR`. Discovery reads top-level `*.toml` files. |
| Inspection works but a live run reports a model error | Inspect the selected agent and any delegate it uses. Check that the local server is available, the configured tags are installed, and models granted tools support tool calls. |
| A run exceeds 120 seconds | The deadline covers the whole request, including handoffs. When the model server is available, try a short prompt directly against the selected specialist to isolate the slow step. |

To list evaluation cases offline or run a model or harness comparison when the server is available, use the [evaluation guide](../evals/README.md).

## Web console on a server

Use a private server account with Python 3.12 or newer, uv and Ollama. Install the models named in your agent specs on that host. Use `ollama list` to check which models are installed and `vikram agents AGENT_NAME` to inspect an installed agent's configuration.

If you have a [wheel built with the browser client](contributing.md#build-and-package-the-web-console), copy it to the server and run the following commands from the directory containing it. The wheel includes the client, icons and fonts. The server only needs the Python runtime and dependencies to serve them.

```sh
uv tool install ./vikram-0.1.0-py3-none-any.whl
vikram web
```

To run directly from a Git checkout, install Node.js 22.12 or newer and npm on the build host, then run the following commands from the repository root.

```sh
npm --prefix web ci
npm --prefix web run build
uv run --locked vikram web --port 8765
```

For remote access, leave the server running and forward its loopback port from your computer.

```sh
ssh -N -L 8765:127.0.0.1:8765 user@your-server
```

Open <http://127.0.0.1:8765> on your computer. This is a single-user console. All clients that reach its loopback socket share the same sessions, skills and agent permissions. Use a private account and an SSH tunnel on the server. Closing the browser or tunnel leaves the scheduler running.

For unattended operation on Linux, install the wheel as above or run `./install.sh` from the checkout after building the client. Save the following user service as `~/.config/systemd/user/vikram.service` and adjust the executable path if needed.

```ini
[Unit]
Description=Vikram web console

[Service]
ExecStart=%h/.local/bin/vikram web
Restart=on-failure
UMask=0077

[Install]
WantedBy=default.target
```

Use `systemctl --user daemon-reload` and `systemctl --user enable --now vikram`. If the user manager normally exits at logout, enable lingering for the service account according to your server policy.

### Sessions, schedules, and usage

- Choose **New session**, name it, and select an installed agent. Each conversation keeps its own history across browser and server restarts. Enter sends a prompt. Shift+Enter adds a line. Select a dot beside the conversation to jump to its prompt. The darker dot marks the current prompt.
- Open **Schedules** to create, edit, pause, or resume a saved prompt. Choose a new session per occurrence or continue an existing session with the same agent. Once, daily, weekday and weekly schedules use their saved IANA time zone. The table shows the next run in your browser's time zone. A nonexistent spring-forward time is skipped. A duplicated fall-back time runs once.
- The worker executes one turn at a time. After downtime, an overdue schedule queues once, then advances to its next future occurrence. Failed and interrupted turns stay visible. Only successful turns enter the agent's follow-up history.
- **Context** shows reported entry-agent tool calls and successful skill file reads. The status bar uses the last successful response's reported input and output tokens and the active Ollama runner's context window. Missing telemetry appears as a dash. Model requests count completed turns' reported requests, including delegation.
- The default data directory is `~/.local/share/vikram/web`, or `$XDG_DATA_HOME/vikram/web` when set. Override it with `--data-dir`. Stop the service before copying its database for a backup.

## Connect an AG-UI client

With `vikram web` and Ollama running, point your AG-UI client at `http://127.0.0.1:8765/api/ag-ui`. This selects Vikram. To select another installed agent, append its name, for example `/api/ag-ui/coder`.

```sh
curl -N http://127.0.0.1:8765/api/ag-ui \
  -H 'Content-Type: application/json' \
  -H 'Accept: text/event-stream' \
  -d '{
    "threadId": "example-chat", "runId": "turn-1",
    "messages": [{"id": "m1", "role": "user", "content": "Say hello."}],
    "tools": [], "context": [], "state": {}, "forwardedProps": {}
  }'
```

Read the server-sent events as they arrive. A successful text reply starts with `RUN_STARTED`, carries text in `TEXT_MESSAGE_CONTENT` deltas, and ends with `RUN_FINISHED`. A run failure can arrive as `RUN_ERROR` after streaming has begun.

AG-UI runs execute independently of the web console’s session queue. The client owns its conversation history. For a follow-up, reuse the thread ID, choose a fresh run ID, and send the prior messages with the new user message. Each request can contain up to 512,000 bytes of JSON. Browser clients must use the server’s origin or relay requests through their own backend. [Pydantic AI AG-UI integration](https://pydantic.dev/docs/ai/integrations/ui/ag-ui/)
