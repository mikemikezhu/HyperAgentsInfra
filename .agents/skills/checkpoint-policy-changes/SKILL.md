---
name: checkpoint-policy-changes
description: Build a checkpoint CSV from archived HyperAgents runs, linking each frozen recommendation and held-out score to its actual parent, code change and pre-mutation Q&A.
---

# Checkpoint policy changes

Use local experiment records to write a CSV. Extract IDs, budgets and scores. Use judgment to summarize patches and identify relevant Q&A. This is a post-run analysis and requires no experiment submission or inference API.

## Inputs and destination

Include all methods in the selected experiment. Use the experiment configuration, run manifest or supplied run directories to identify the task and method labels. Each public `generate_…` run has a sibling `<run_name>_private` containing its checkpoints and held-out results. If the comparison includes multiple runs of one method, distinguish them by run label in the `Method` column.

Include every frozen token checkpoint recorded for each run unless the request specifies a subset. Write `checkpoint_policy_changes.csv` in the experiment’s analysis output directory (typically `experiments/analysis/<comparison>/`) or at the requested path.

## Build each row

1. Read the JSON records with `metric == "tokens"` in `<run_name>_private/checkpoints/`. Each frozen record gives the `budget` in individual tokens and the `selected_version_id`. Follow its `test_run_id` to `private_test_results/<test_run_id>_summary.json` in the same private directory, including when a test result was reused. Read `metric` and `mean` from `domains[task]`. Use the evaluator’s metric and units. Convert a fraction to a percentage only when reporting the metric as a percentage. Leave an unmeasured score blank and report missing results. The existing archive readers are `measurement.held_out.read_checkpoints` and `summary_path`.
2. Locate the selected public version in `gen_<id>/` or `islands/<island>/versions/gen_<id>/` and read `parent_genid` in its `metadata.json`. For a version copied between islands, identify the producing island from `mutation.json` under `gen_output_dir` and resolve the path inside the selected archive. See `map_versions` in [the strategy analysis](../../../analysis/compare_agent_strategies.py). A literal `initial` version or a seed with a null parent has parent `N/A` and change `Initial policy.` Keep its recorded selected ID.
3. Read the child’s `agent_output/model_patch.diff` against its actual parent. In one or two sentences, name the relevant file or component and explain what changed in observable behavior. Distinguish a change in the task agent from a change confined to the meta-agent, tools or offline analysis. Check the executed code path before describing a new helper as active. A higher test score alone does not establish what caused it.
4. Read the mutation input in the child’s `agent_output/meta_agent_chat_history.md`. The first `Input:` entry contains the context supplied to the mutation agent, including version-labelled lineage Q&A when available. Quote the single most directly relevant question verbatim and summarize its matching recorded answer, preserving its scope. Prefer the parent’s entry. If using an ancestor, identify that version in the answer. Use only Q&A visible before mutation. If the method has no Q&A, or the version is an initial policy, fill both fields with `N/A`. If Q&A is present but none addresses the change, use `No directly relevant Q&A found` for the question and `N/A` for the answer. Flag missing source evidence separately from these cases.

## Write and verify

Use these columns in order. Replace the last heading with the held-out metric’s name and display unit. Omit the parentheses for a unitless metric.

```csv
Method,Checkpoint (M tokens),Parent version,Selected version,Question before mutation,Answer before mutation,Code change w.r.t. parent,Test <metric> (<unit>)
```

Write UTF-8 CSV with BOM for spreadsheet use. Express budgets in millions, retaining fractional millions when present. Use `v<number>` for numeric version IDs, `initial` for a literal initial ID, and two decimals without a percent sign for percentage scores. Keep one row per included run and frozen budget, ordered by method, run and ascending budget. If several checkpoints recommend the same version from the same run, reuse its annotation and read each checkpoint’s own score record.

Reopen the CSV and verify the header, one row per included run–budget pair, and agreement with the archived IDs and held-out scores. Report the output path, row count and any missing evidence.
