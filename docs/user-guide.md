# Running Vikram

## Start with the agent list

Open a terminal in the checkout containing `pyproject.toml`. You need uv and Python 3.12 or newer. The first sync installs the locked dependencies. You can inspect the team with Ollama stopped or busy.

```sh
uv sync --locked
uv run --locked vikram agents
```

With the bundled specs, the output is

```text
vikram (default)  Answer requests and coordinate specialists.
planner  Break a task into steps and identify what would verify each step.
```

To see which model, tools, and delegates an agent will use, inspect its name. The result is JSON. For example, Vikram lists `planner` under `delegates` and `delegate_task` under `allowed_tools`.

```sh
uv run --locked vikram agents vikram
```

## Get a live reply

When you are ready for inference, run Ollama locally. The CLI connects to `http://127.0.0.1:11434/v1`. If the Ollama app or service is already running, use that instance. Otherwise, start the installed server in a separate terminal with `ollama serve`. If you need the model used by the bundled specs, download it once with `ollama pull gemma4:e4b-it-qat`.

```sh
uv run --locked vikram run "Ask the planner for a two-step picnic plan, then summarize it."
uv run --locked vikram run --agent planner "Plan a picnic for four."
```

The first request goes to Vikram, who can call the planner and use its answer. The second goes straight to the planner. Each request starts fresh, so include any context you want the agent to use. A successful command prints the answer to stdout and exits with 0. Run `uv run --locked vikram run --help` to see the available options without starting Ollama.

## Use your own agent specs

To try a different Ollama model tag for one agent, copy the bundled specs into a new directory. Run these commands from the checkout.

```sh
mkdir my-agent-specs
cp src/vikram/agents/specs/*.toml my-agent-specs/
export VIKRAM_AGENTS_DIR="$PWD/my-agent-specs"
```

Edit the top-level `model` in the relevant file and keep `provider = "ollama"`. Run `uv run --locked vikram agents vikram` (or substitute the agent you edited) to verify the binding before inference. The directory supplies the entire team and must include an agent named `vikram`. Each agent keeps its own binding when another agent calls it. Restart any open `stdio` process after editing its specs. Run `unset VIKRAM_AGENTS_DIR` to return to the bundled team. [Agent spec reference](architecture.md#agent-specifications)

## Call the CLI from another process

Start `uv run --locked vikram stdio`. Write one UTF-8 JSON object and a newline per request, then read one reply line. The default agent is `vikram`. To address the planner, send this line when Ollama is available.

```jsonl
{"version":"1","agent":"planner","prompt":"Plan a picnic for four."}
```

You can check the pipe offline with a request missing its required prompt.

```sh
printf '%s\n' '{"version":"1"}' | uv run --locked vikram stdio
```

```jsonl
{"version":"1","status":"failed","code":"invalid_request","message":"prompt: Field required"}
```

Read `status` for each request. A completed reply includes `output`, the entry agent, its provider and model, and the total model request count. A failed reply includes a code and message. The process continues after a failed request and exits with 0 at normal EOF. [Protocol reference](architecture.md#private-json-lines)

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| Startup exits with 2 and names a TOML file | Fix the listed fields in that file, then run `vikram agents` through uv again. Every spec needs an explicit top-level `provider` and nonblank `model`, including agents you did not select. |
| The requested agent is unknown or a new spec is missing | Run `uv run --locked vikram agents` to see the discovered names. Check the `name` inside the spec and the directory selected by `VIKRAM_AGENTS_DIR`. Discovery reads top-level `*.toml` files. |
| Inspection works but a live run reports a model error | Inspect the selected agent and any delegate it uses. Check that the local server is available, the configured tags are installed, and models granted tools support tool calls. |
| A run exceeds 120 seconds | The deadline covers the whole request, including handoffs. When the model server is available, try a short prompt directly against the selected specialist to isolate the slow step. |

To list evaluation cases offline or run a model or harness comparison when the server is available, use the [evaluation guide](../evals/README.md).
