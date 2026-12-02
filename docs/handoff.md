# Project handoff

**Snapshot, 2026-11-29.** The working checkout contains a CLI with two cooperating agents, a versioned subprocess interface, and two evaluation suites. At handoff, the scaffold and guides are local changes on `main` above `98cc93d` (`Initialize uv Python package`). If you resume from a fresh clone, check that it includes these files before starting work.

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
| Interfaces | The CLI lists and inspects agents, runs one prompt, or serves ordered JSON lines over private pipes. Every request starts with an empty history. A future web backend can launch `vikram stdio` and reuse that contract. [CLI](../src/vikram/cli.py) · [Protocol](architecture.md#private-json-lines) |
| Evaluations | The harness suite fixes the provider/model across candidates and their reachable delegates and grades observed tool returns. The model suite varies Ollama tags against the same direct prompts, settings, and grader. Each suite ships with two starter cases. [Eval commands, cases and reports](../evals/README.md) |

The current scope ends at the CLI and local Ollama. Web and desktop apps, persisted conversations, and cloud providers are outside this scaffold. The architecture notes capture the retrospective's guidance for future work, including session ownership and evidence from delegates. [Design decisions](architecture.md#decisions-from-the-vikram-project-retrospective)

## Verification and open work

- **Verified offline on 2026-11-29.** All 11 CLI and catalog tests and all 3 evaluation tests passed with in-process models. The bundled agents listed correctly, inspection showed Vikram's then-current route to the planner, both eval suites listed their cases, and `stdio` returned `invalid_request` for a request missing its prompt. [Test commands and fixtures](contributing.md#validate-a-change)
- **Live inference remains unverified.** Earlier live attempts timed out. The owner was running a local benchmark at handoff and requested that Ollama be left alone. The offline results establish harness behavior with a test model. They do not establish local model availability, latency, or live tool-call behavior.
- **When live checks resume**, start with the direct coder command in the user guide, then try the coordinator handoff. To grade the routing under a common model, use matching eval specs and inspect the `explicit-coder-handoff` case. It grades the tool return and target. [Live CLI examples](user-guide.md#get-a-live-reply) · [Harness evaluation](../evals/README.md#run-a-harness-comparison)
