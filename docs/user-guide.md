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
