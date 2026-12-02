# Evaluating harness changes and model changes

Run these repository tools from the project root. The optional `evals` dependency group supplies Pydantic Evals.

| Suite | What varies | What stays fixed | Starter cases |
| --- | --- | --- | --- |
| Harness | Registered agent configuration, or harness code across revisions | One model tag, cases, expected tool outcomes and grader | An explicit coder handoff and a direct answer |
| Models | Model tag | Request text, single-call adapter, generation settings, cases and grader | Extract an order ID and choose a value satisfying two constraints |

## Inspect or validate offline

```sh
uv run --locked --group evals python -m evals list
uv run --locked --group evals python -m unittest evals.test_suites -v
```

The tests use in-process models and disable live model requests. They check that a claimed handoff without a tool return fails the harness case, that candidate models receive matched requests, and that truncated answers remain unscored.

## Run a harness comparison

The bundled agents use different models. To compare their routing under a common model, copy the bundled specs to an `eval-agent-specs` directory and set both `model` fields to the same installed, tool-capable Ollama tag. Set `skills = false` in the copies for a routing-only comparison that does not depend on the skills installed on your machine. Keep the production specs unchanged.

```sh
VIKRAM_AGENTS_DIR="$PWD/eval-agent-specs" uv run --locked --group evals python -m evals harness \
  --agents vikram coder > harness.jsonl
```

Before inference, the runner checks the selected agents and their transitive delegates for a common provider and model tag. When bindings differ, it names the mismatch. The coder has no delegation tool, so as a standalone control it should fail the explicit-handoff case. The grader compares the entry agent's ordered tool returns, target agents and outcomes against the expected route. The final reply and total model request count are also recorded.

To compare revisions of Vikram, run the same command with `--agents vikram` in each checkout and save each report under a distinct name. Match the model artifact, provider settings, suite fingerprint and dependency lock before attributing a difference to a harness change.

Harness runs discover agents from the same TOML directory as the CLI, including a directory chosen with `VIKRAM_AGENTS_DIR`. The report's `experiment_metadata.agent_specs_sha256` fingerprints the resolved team definitions, including prompts, allowed tools, delegate targets, provider and model bindings and generation settings. Formatting-only edits preserve the fingerprint.

## Run a model comparison

Replace the example tags with the installed Ollama models to compare. This suite calls the provider directly and operates independently of the agent catalog.

```sh
uv run --locked --group evals python -m evals models \
  --models model-a:tag model-b:tag --repeat 3 > models.jsonl
```

Each attempt starts with the same user message and makes one direct Pydantic AI model request with no tools, delegation or conversation history. The adapter requests temperature zero and a 512-token output limit. Thinking follows the provider default. Record effective thinking settings and model digests alongside the run when comparing across installations. Grading uses case-sensitive equality after trimming surrounding whitespace.

## Read and extend the reports

Stdout contains one JSON report per candidate. Read `experiment_metadata` for the track, agent, model tag, repeat count, judge and SHA-256 fingerprints of the suite, runtime code and lockfile. Completed entries under `cases` include expected and actual output, assertions and attempt duration. Timeouts and task errors appear under `failures` and receive no score. An incorrect completed answer has a false assertion. The command finishes all candidates and exits with 1 if a case or its evaluation failed.

Cases and candidates execute sequentially. The default is one attempt per case. `--repeat N` runs every case N times, including successful cases. Report first-attempt accuracy alongside coverage and duration. For repeated runs, keep attempts grouped by `source_case_name` and report how many were unscored. The starter cases exercise the comparison method and cover a narrow set of behaviors.

Add routing cases and their expected tool returns in [harness.py](harness.py). Add model prompts and reference answers in [models.py](models.py). Use the same case and grader revision for every candidate in a comparison. Both suites use the standard [Pydantic Evals dataset and case API](https://pydantic.dev/docs/ai/api/pydantic_evals/dataset/).
