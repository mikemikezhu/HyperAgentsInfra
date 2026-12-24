# Paper Review with Cairn

This entry point uses `openai/Qwen/Qwen3.8-Flash-Next-FP8` through the existing
LiteLLM client at `http://cn-d003.server.mila.quebec:8080/v1`. It requests CPU
resources and does not start vLLM or load model weights.

## Shared launcher for IMO Grading and Search Arena

The `mila/imo-grading/qwen3.8-flash-next-fp8/` and
`mila/search-arena/qwen3.8-flash-next-fp8/` directories contain task metadata,
independent source pins and thin wrappers for the shared profiles. They call
this launcher; they do not duplicate the search, scoring or recovery code.
`task.env` supplies the domain, training subset and dataset filename family used
by the existing data-isolation checks. ID columns come from the evaluation
manifest (`Grading ID` for IMO), and scoring uses the algorithm's domain adapter.

Paper Review and IMO Grading pin the same Baseline, QA, MAP-Only and QA-MAP commits
in their respective `source_shas.env` files. Search Arena has separate pins.
Set `MAP_SHA` to the reviewed `remote-api/map-hyperagents` commit in both files
before preparing MAP-Only or all profiles. Search Arena has no MAP-Only profile.
Keep the original pins and source snapshots for queued or continuing jobs.

From the Infra root, after fetching the pins and setting the environment below:

```bash
bash mila/imo-grading/qwen3.8-flash-next-fp8/prepare_worktrees.sh gvf_lambda10_sibling0
bash mila/imo-grading/qwen3.8-flash-next-fp8/prepare_worktrees.sh gvf_map
mila/imo-grading/qwen3.8-flash-next-fp8/token_run.sh --submit gvf_lambda10_sibling0
mila/imo-grading/qwen3.8-flash-next-fp8/token_run.sh --submit gvf_map
```

Replace `imo-grading` with `search-arena` for Arena. All token profiles keep the
same 36-hour CPU allocation and allocation-filling loop. Both `afterok` continuation
and `TIMEOUT` recovery retain the task-specific wrapper/configuration. Ordinary
`long_run.sh` segment entries remain available; MAP's entry uses the token runner.
Outputs are under `<task>-<profile>-qwen38-flash-next-fp8-cairn/source/outputs/`.

For Code Search on Paper Review and IMO Grading, append
`--run_baseline no_selfimprove` to both `prepare_worktrees.sh` and the launch
or manual resume command. This fixes the Meta Agent and uses a separate
`<task>-fixed-<profile>` directory. Automatic continuations and timeout recovery
carry the option forward. Omit it for Recursive Code Search, where the Meta
Agent evolves. The Task Agent evolves in both settings.

The sampling/test protocol is unchanged: compressed/GVF/MAP train 10, validation
50, test 50 × 3 (original-full retains train 50). All three tasks optimize accuracy.
IMO also reports normalized MAE. Arena's train/validation splits contain 98/97
rows; the existing sampler uses their actual size. No remote search engine or new
judge is needed for Arena: the TaskAgent compares the two recorded conversations.
MAP checkpoint recommendations are tested at round boundaries by the existing
MAP loop, and those test results never enter search decisions.

## Before running

The model-specific `source_shas.env` pins each method's reviewed adaptation commit.
Fetch those commits on Mila, then run `prepare_worktrees.sh` there.
Do not use the repository-root 27B pins for these experiments.

Required environment settings, inherited from the submitting shell:

- `LITELLM_KEY`: the existing Mila API credential. Do not save it in this repo,
  pass it as a command-line argument, or print it.
- `HYPERAGENTS_APPTAINER_IMAGE`: a separately built text SIF from the adapted
  GVF branch's `Dockerfile.text` / `requirements-text.txt`, also usable by the
  other methods. Keep the existing 27B SIF intact.
- `HYPERAGENTS_TOKENIZER_PATH`: a self-contained local directory of tokenizer
  files from revision `236dfdf285828023ca3bcd3f37366c58a3469b13` of
  `Qwen/Qwen3.8-Flash-Next-FP8`. Include its configuration, tokenizer data and
  `chat_template.jinja`; materialize HF cache symlinks before using this directory
  as the container's read-only bind mount. No model weights are needed.

The host environment defaults to `~/venv` (override with
`HYPERAGENTS_VENV_PATH`). It must have the text runtime and tokenizer dependencies;
the separately built container has its own environment. Singularity 3.7.1 is
loaded by the launcher. No environment or image is installed by these scripts.

## Experiment layout and submission

Source worktrees are detached at their pinned commits under:

```text
~/scratch/HyperAgents/experiments/
    paper-review-<profile>-qwen38-flash-next-fp8-cairn/source/
```

Paper Review and IMO Grading use these main profiles for both search frameworks.

| Profile | Train / validation | Search |
| --- | --- | --- |
| `original-compressed10` | 10 / 50 | Baseline, selection λ=10, random per generation |
| `gvf_lambda10_sibling0` | 10 / 50 | QA, selection λ=10, zero siblings |
| `map_only` | 10 / 50 | MAP-Only, fixed code length and diversity on a 3 × 3 grid |
| `gvf_map` | 10 / 50 | QA-MAP, two islands, shared batch per round |

For MAP-Only, pass `map_only` to both `prepare_worktrees.sh` and
`token_run.sh --submit`. The two islands share a batch, a reference set of up
to 20 programs, a diversity cache and running min/max bounds. The search
restores these from `state.json` at each round and on recovery. Both MAP
profiles use the same selection, re-evaluation and migration settings.

Each condition uses one search run with staged evaluation disabled. QA and
QA-MAP keep the Question Module fixed while generating questions and answers
dynamically. Leave QA's `--edit_question_module` option unset for these runs.
`original-full` and `gvf_lambda5_sibling0` remain available for historical comparisons.

Paper Review uses **192M** search tokens per run, with checkpoints at **6M,
12M, 24M, 48M, 96M and 192M**. IMO Grading adds a **384M** checkpoint and
uses **384M** search tokens per run. Both MAP islands share the task budget.
Held-out evaluations use 50 samples and three repeats, outside the search budget.
Active search time checkpoints are 2, 4, 6, 8, 10, 12, 24, 48, 72 and 96 hours.
Token thresholds are checked at the engine's accounting boundaries. In-flight work can
finish beyond the budget. Recommendations use only evaluations eligible at each threshold.
A threshold with no eligible recommendation is reported as unavailable and cannot
be completed with a later version.

All Paper Review runs on the Mila remote API request 1 CPU on `unkillable-cpu`, including smoke
and generation/wallclock runs. The token profiles request 8 GB and 36 hours.
Each has one evaluation worker (one per island for MAP). Submit from the Infra
root with the shared wrapper.

```bash
mila/paper-review/qwen3.8-flash-next-fp8/token_run.sh --submit original-compressed10
```

Within the allocation the launcher repeatedly advances one generation or one MAP
round. After each unit, it checks search and held-out results. It starts another
unit if Slurm's remaining time covers 1.25 times the slower of the last two unit
durations. Otherwise it submits the same profile with
`afterok:<current job ID>` and the successor continues from its archive or MAP
state. MAP tests pending frozen checkpoints after each round and its migration,
before starting the next round. Tests reuse matching completed results and are
excluded from search tokens and active search time; the allocation estimate
includes their actual duration. A timeout during boundary testing resumes the
unfinished tests before new search work. Repeated pending test
attempts are spaced by at least one minute and use the same time check. Once the results are
complete, the current job exits immediately. The estimate cannot guarantee that
an unusually slow generation, round or held-out evaluation will fit.

At the start of each token job Slurm registers a five-minute CPU watcher with
`afternotok` and `--kill-on-invalid-dep=yes`. A successful job automatically
retires its watcher. On failure the watcher checks the parent allocation with
`sacct` (or the controller while accounting catches up). Only a confirmed `TIMEOUT` submits a fresh 36-hour allocation; a
cancellation or a program error ends that chain. The recovery checks the last
job ID under the run lock so a delayed watcher cannot resume a newer run.

For single-island token jobs, completed mutations and train/validation harness
calls have host-private checkpoints. Recovery restores their working state and
output, then retries the interrupted call. The original root remains clean,
usage from interrupted attempts remains in the search ledger, and the engine
uses its native scoring and checkpoint logic. Initial evaluations save each
prediction atomically. The generation archive and its evaluation record are
reconciled before continuing. Temporary snapshots on shared scratch are
released after a verified unit. MAP resumes its native island operations and
completed held-out repeats. GVF history updates and MAP question artifacts become
visible only after a complete write. An outstanding API request may have to run again.

Use `token_run.sh --submit <profile>` for all token profiles. Both `gvf_map/long_run.sh`
and `map_only/long_run.sh` start the corresponding MAP token run. The eight single-island `<profile>/long_run.sh`
scripts retain their published 12-hour generation/wallclock settings. As before,
use separate prepared experiment roots for independent runs of the same
profile. Smoke uses its original launcher path.

The alternative λ profiles, both reason-selector profiles and `structured_history`
share this scheduling and measurement protocol. The launcher records the
endpoint, source SHA, tokenizer hashes and SIF hash and checks them on resume.
Each method retains its own source, initial evaluation and output directories.
The single-island engine passes `iterations_left=0` to the meta-agent when
called for one generation at a time. The seed meta-agents ignore this optional
argument. An evolved meta-agent could read it.

## GVF-MAP smoke and long run

Submit the single smoke from the Infra root:

```bash
sbatch mila/paper-review/qwen3.8-flash-next-fp8/gvf_map/smoke.sh
```

This separate 2-hour job writes to an output ending in `_smoke`. It runs two
islands, one step per round, capacity two, two samples for each of train,
validation and test, and one test repeat. The two islands share a 6M search
token stop threshold and freeze recommendations at 1M/3M/6M. The smoke takes
one round, then invokes the engine again within the same allocation to finish.
There is no formal continuation submission from the smoke.

The QA-MAP formal profile uses five steps per round, capacity eight, one
re-evaluation per step, alpha 0.2, beta 0.1, four candidate questions, up to two
features with at most three bins, lineage depth three and one migrant. Its
structured QA and call-level accounting come from the pinned
`remote-api/gvf-map-hyperagents` source. The two islands may issue concurrent
requests. The single-island profiles retain their original recommendation and
parent-selection rules.

## Model settings and remaining validation

Thinking-mode sampling is `temperature=1`, `top_p=.95`, `top_k=20`, `min_p=0`,
`presence_penalty=0`, `repetition_penalty=1`, with `preserve_thinking=true`.
The agent default effort is `xhigh`; Frozen QA remains `medium`, and the A4
selector remains `xhigh`. Existing output/thinking caps are retained:
16384/12288 for ordinary calls, 10240/6144 for QA, and 8192/6144 for the selector.
The ordinary thinking cap also remains bounded by three quarters of that call's
output cap. API-reported reasoning tokens are part of completion tokens, not an
additional charge in total-token accounting.

The configured 262144 context limit must match Cairn's actual deployment. The
earlier basic, tool-roundtrip and small grammar tests do not verify the complete
sampling combination, thinking caps, actual QA/parent grammars, multi-turn
tokenization or complete container execution. These remain deployment checks;
GVF-MAP additionally requires the actual MAP QA JSON schema to be accepted by
the endpoint, including multi-turn evidence reads and the existing one-correction
path. A small grammar test alone does not verify this.
As with the other profiles,
the scripts do not automatically probe the service, drop unsupported fields,
substitute another model or switch to local inference.

References: [model settings](https://huggingface.co/Qwen/Qwen3.8-Flash-Next-FP8),
[Mila partitions](https://docs.mila.quebec/technical_reference/clusters/mila/partitions/).
