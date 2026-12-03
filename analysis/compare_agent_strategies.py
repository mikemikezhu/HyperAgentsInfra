"""比较不同方法在同一任务、同一目标 token 预算内产生的策略多样性。

从指定归档还原候选执行任务时使用的代码。Qwen 逐个阅读匿名候选，为每个
版本写一份带源码证据的策略摘要。随后固定成功生成的摘要，以五种匿名排列分别
请 Qwen 分组。每轮只计入 result 中实际分组的成员，按 mapping 查找来源。
候选来源、预算依据、匿名映射和回答保存在本地 JSONL，
供 notebooks/agent_strategy_analysis.ipynb 统计和复核。

--dry-run 只做本地预检；--run 才调用模型。--run-dir LABEL PATH 可重复指定，
PATH 为公开运行目录 generate_<run_id>，与其 _private 目录同级。依赖含 gvf
和 measurement 模块的 HyperAgents 源码，默认读取 Infra 同级仓库，也可通过
HYPERAGENTS_SOURCE_DIR 指定。
"""

import argparse
import ast
from collections import Counter
from dataclasses import dataclass
import fcntl
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
import tokenize

# Infra and the analysis-capable HyperAgents checkout are sibling repositories.
INFRA = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("HYPERAGENTS_SOURCE_DIR", str(INFRA.parent / "HyperAgents")))
from gvf import backfill, qa_runner
from measurement import TOKEN_LOG_PATH_ENV, token_accounting

SUMMARY_PROMPT = """You are reviewing the source code of an agent whose task is to {task}.
Starting at TaskAgent.forward(inputs), trace how the agent processes an input for
this task and produces its output. Summarize the strategy used on that path. If a
behavior is conditional, state what triggers it. Include one short verbatim excerpt
from that path that supports the main claim. Return only a JSON object with two
strings: "summary" (up to 120 words) and "evidence" (the excerpt)."""

GROUP_PROMPT = """The task is to {task}. Group these anonymized agents by their primary
strategy for solving the task. Assign each agent to exactly one group. Treat superficial
implementation or wording differences as the same strategy when the underlying approach
is unchanged. Give each group a short name and justify it using the supplied evidence.
Return only a JSON object with a "groups" array. Each group has "name", "members"
(an array of the supplied agent IDs), and "reason"."""
SEEDS = range(5)
SUMMARY_OUTPUT = 12288
GROUP_OUTPUT = 32768


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


@dataclass
class Version:
    folder: Path
    root: Path
    commit: str
    upper: int | None       # Evidence the patch already existed at this cost.
    proof: str

    @property
    def number(self):
        return int(self.folder.name.removeprefix("gen_"))


def single_versions(run, private, checkpoint):
    totals = token_accounting.scan_generation_token_totals(run)
    if token_accounting.cumulative_total(totals) < checkpoint["cumulative_tokens_at_freeze"]:
        raise ValueError(f"Archived search token total is below the frozen checkpoint total: {run}")
    cost = totals.pop("initial")
    frozen = checkpoint["completed_generation_at_freeze"]
    totals = {gen: charge for gen, charge in totals.items() if gen <= frozen}
    eval_costs = {}
    for row in token_accounting.read_evaluation_records(private):
        key = str(row["version_id"])
        eval_costs[key] = min(row["evaluation_cost_tokens"], eval_costs.get(key, float("inf")))
    root = run / "gen_initial" / "hyperagents"
    for number, charge in sorted(totals.items()):
        cost += charge
        folder = run / f"gen_{number}"
        if not (folder / "metadata.json").is_file():
            raise ValueError(f"Missing generation metadata: {folder}")
        if not charge and not list((folder / "measurement").glob("token_log*.jsonl")):
            raise ValueError(f"Missing generation token log: {folder}")
        upper = min(cost, eval_costs.get(str(number), cost))
        yield Version(folder, root, checkpoint["test_config"]["root_commit"], upper,
                      "completed evaluation" if upper < cost else "completed generation")


def map_versions(run, checkpoint):
    usage = token_accounting.read_map_usage(run)
    if token_accounting.map_usage_total(usage) < checkpoint["cumulative_tokens_at_freeze"]:
        raise ValueError(f"Incomplete global MAP token ledger: {run}")
    for island in sorted((run / "islands").iterdir()):
        root = island / "bootstrap/gen_initial/hyperagents"
        commit = read_json(island / "bootstrap/ready.json")["commit"]
        # Each island performs its mutations sequentially, while different islands overlap.
        # A completed evaluation of this version, or model call in the next native
        # mutation on this island, proves this patch had already been produced.
        evaluation_times = {}
        for file in (island / "evaluations").glob("*/completed.json"):
            event = read_json(file)
            key = str(event["version_id"])
            bound = (event["completed_at_ns"], "completed evaluation")
            for log in (file.parent / f"gen_{key}" / "measurement").glob("token_log*.jsonl"):
                with log.open() as handle:
                    first = next(handle, None)
                if first:
                    bound = min(bound, (json.loads(first)["completed_at_ns"], "evaluation model call"))
            evaluation_times[key] = min(bound, evaluation_times.get(key, bound))
        folders = sorted((island / "versions").glob("gen_[0-9]*"),
                         key=lambda f: int(f.name[4:]), reverse=True)
        next_call = None
        for folder in folders:
            metadata = read_json(folder / "metadata.json")
            if metadata["parent_genid"] is None:
                continue
            # mutation.json retains the producing island even on a migrated copy.
            mutation = read_json(folder / "mutation.json")
            if Path(mutation["gen_output_dir"]).parents[1].name != island.name:
                continue
            vid = folder.name[4:]
            bounds = []
            if vid in evaluation_times:
                bounds.append(evaluation_times[vid])
            if next_call is not None:
                bounds.append((next_call, "subsequent island mutation"))
            when, proof = min(bounds) if bounds else (None, "no completion bound")
            upper = token_accounting.map_usage_total(usage, when) if when is not None else None
            yield Version(folder, root, commit, upper, proof)
            log = folder / "measurement/token_log.jsonl"
            if log.is_file():
                with log.open() as handle:
                    first = next(handle, None)
                if first:
                    next_call = json.loads(first)["completed_at_ns"]


def policy_source(repo):
    """Follow local Python imports from the evaluated agent, without executing its code."""
    available = {p for p in qa_runner.list_source_files(repo)
                 if p.endswith(".py") and (repo / p).is_file() and not (repo / p).is_symlink()
                 and not any(p == s or (s.endswith("/") and p.startswith(s))
                             for s in backfill.PROTECTED_PATHS)}
    entry = qa_runner.EVALUATION_AGENT_PATH
    if entry not in available:
        raise ValueError(f"Missing task entry {entry} in reconstructed agent")
    modules = {p.removesuffix(".py").removesuffix("/__init__").replace("/", "."): p
               for p in available}
    source, trees = {}, {}
    reads_docstrings = False
    pending = [entry]
    while pending:
        name = pending.pop()
        if name in source:
            continue
        raw = (repo / name).read_text(encoding="utf-8")
        tree = ast.parse(raw, filename=name)
        trees[name] = tree
        # Drop researcher comments, but preserve literal source for evidence quotes.
        lines = raw.splitlines(keepends=True)
        for token in tokenize.generate_tokens(StringIO(raw).readline):
            if token.type == tokenize.COMMENT:
                row, col = token.start
                lines[row - 1] = lines[row - 1][:col] + "\n"
        source[name] = lines
        imports = set()
        for node in ast.walk(tree):
            if (isinstance(node, ast.Name) and node.id in {"__doc__", "getdoc"}
                    or isinstance(node, ast.Attribute) and node.attr in {"__doc__", "getdoc"}):
                reads_docstrings = True
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                package = Path(name).parent.parts
                prefix = package[:len(package) - node.level + 1] if node.level else ()
                base = ".".join((*prefix, node.module or "")).strip(".")
                imports.add(base)
                imports.update(f"{base}.{alias.name}".strip(".") for alias in node.names)
        # The project's tool loader discovers agent/tools/*.py at runtime.
        if name == "agent/tools/__init__.py":
            pending.extend(sorted(p for p in available if Path(p).parent.as_posix() == "agent/tools"))
        for module in imports:
            parts = module.split(".")
            for end in range(1, len(parts) + 1):
                path = modules.get(".".join(parts[:end]))
                if path:
                    pending.append(path)
    # Module documentation can identify the search method or disclose training
    # results. Keep it only when the agent actually reads documentation.
    if not reads_docstrings:
        for name, tree in trees.items():
            if ast.get_docstring(tree, clean=False) is not None:
                doc = tree.body[0]
                if len(tree.body) == 1 or tree.body[1].lineno > doc.end_lineno:
                    del source[name][doc.lineno - 1:doc.end_lineno]
                    del tree.body[0]
    return ({name: "".join(source[name]) for name in sorted(source)},
            digest({name: ast.dump(tree) for name, tree in trees.items()}))


def collect(label, run, task, budget):
    private = run.with_name(run.name + "_private")
    checkpoints = [read_json(p) for p in (private / "checkpoints").glob("*.json")]
    matches = [c for c in checkpoints if c.get("metric") == "tokens" and c.get("budget") == budget]
    if len(matches) != 1 or set(matches[0]["test_config"]["domains"]) != {task}:
        raise ValueError(f"{label}: expected a {budget}-token checkpoint for {task} in {private}")
    checkpoint = matches[0]
    versions = (map_versions(run, checkpoint) if (run / "islands").is_dir()
                else single_versions(run, private, checkpoint))
    candidates = []
    excluded = Counter()
    with TemporaryDirectory(prefix="agent-strategies-") as work:
        fingerprints = {}
        for version in sorted(versions, key=lambda v: v.number):
            folder = version.folder
            patches = backfill.patch_chain(str(folder.parent), str(version.number))
            meta = read_json(folder / "metadata.json")
            own = len(meta["curr_patch_files"])
            if own and any(not Path(p).is_file() for p in patches[-own:]):
                raise ValueError(f"Archive is missing a recorded mutation patch: {folder}")
            if not own or not backfill.own_patch(str(folder.parent), str(version.number)).strip():
                excluded["empty patch"] += 1
                continue
            if version.upper is None or version.upper > budget:
                print(f"  {label} v{version.number}: not proven within budget "
                      f"({version.proof}, upper bound {version.upper})")
                excluded["budget"] += 1
                continue
            repo = Path(work) / version.commit
            if not repo.exists():
                subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout",
                                str(version.root), str(repo)], check=True)

            def materialize(chain):
                if not backfill.reconstruct_version(str(repo), version.commit, chain):
                    raise ValueError(f"Could not reconstruct {label} {folder} from its patch chain")
                return policy_source(repo)

            parent = (version.commit, tuple(patches[:-own]))
            if parent not in fingerprints:
                try:
                    _, fingerprints[parent] = materialize(parent[1])
                except SyntaxError:
                    fingerprints[parent] = None  # A later mutation may repair it.
            try:
                source, fingerprint = materialize(patches)
            except SyntaxError as exc:
                fingerprints[version.commit, tuple(patches)] = None
                print(f"  {label} v{version.number}: invalid task source {exc.filename}:{exc.lineno}")
                excluded["invalid task source"] += 1
                continue
            fingerprints[version.commit, tuple(patches)] = fingerprint
            if fingerprint == fingerprints[parent]:
                excluded["unchanged task policy"] += 1
                continue
            candidates.append(dict(method=label, version=version.number, archive=str(run),
                                   folder=str(folder.relative_to(run)), root_commit=version.commit,
                                   budget_upper_bound=version.upper, budget_evidence=version.proof,
                                   source_hash=digest(source), source=source))
    print(f"{label}: {len(candidates)} candidates; exclusions: {dict(excluded)}")
    return candidates


def messages(instruction, task, material):
    return [{"role": "system", "content": instruction.format(task=task)},
            {"role": "user", "content": json.dumps(material, ensure_ascii=False)}]


def prompt_length(tokenizer, chat):
    return len(tokenizer.apply_chat_template(chat, tokenize=True, add_generation_prompt=True,
                                             enable_thinking=True, return_dict=False))


def grouping_input(summaries, seed):
    ordered = list(summaries)
    random.Random(seed).shuffle(ordered)
    mapping, material = {}, {}
    for i, key in enumerate(ordered, 1):
        alias = f"Agent {i:03}"
        mapping[alias] = key
        material[alias] = summaries[key]
    return mapping, material


def validate_answer(kind, answer, material):
    if not isinstance(answer, str):
        raise ValueError("Model returned no answer text")
    result = qa_runner._decode_json_reply(answer)
    if kind == "summary":
        if not isinstance(result, dict) or not all(isinstance(result.get(k), str) and result[k].strip()
                                                   for k in ("summary", "evidence")):
            raise ValueError("Expected a summary and a source excerpt")
        return {k: result[k] for k in ("summary", "evidence")}
    groups = result["groups"]
    unassigned = set(material)
    assigned_groups = []
    if not isinstance(groups, list):
        raise ValueError("Expected an array of groups")
    for g in groups:
        if not all(isinstance(g[k], str) and g[k].strip() for k in ("name", "reason")):
            raise ValueError("Missing group name or reason")
        if not isinstance(g["members"], list):
            raise ValueError("Expected an array of group members")
        members = []
        for alias in g["members"]:
            if isinstance(alias, str) and alias in unassigned:
                members.append(alias)
                unassigned.remove(alias)
        if members:
            assigned_groups.append({**g, "members": members})
    if not assigned_groups:
        raise ValueError("No supplied agent IDs were assigned to a group")
    return assigned_groups


def do_judgments(args, candidates, tokenizer, stream, call_model):
    """Reuse recorded summary outcomes and completed groupings for this protocol."""
    protocol = dict(task=args.task, description=args.task_description, budget=args.token_budget,
                    methods=[label for label, _ in args.run_dir],
                    model=args.model, endpoint=args.api_base, temperature=0, enable_thinking=True,
                    summary_prompt=SUMMARY_PROMPT, group_prompt=GROUP_PROMPT,
                    output_limits=[SUMMARY_OUTPUT, GROUP_OUTPUT], seeds=list(SEEDS))
    origins = [{k: v for k, v in c.items() if k != "source"} for c in candidates]
    signature = digest([protocol, origins])
    stream.seek(0)
    done = {}
    while True:
        start = stream.tell()
        line = stream.readline()
        if not line:
            break
        if not line.endswith("\n"):
            if start == 0:
                raise ValueError("Output has no complete analysis record; select another output path")
            stream.seek(start)
            stream.truncate()  # An interrupted final append was never committed.
            break
        record = json.loads(line)
        if record["signature"] != signature:
            raise ValueError("Output contains different inputs or settings; select another output path")
        if record["valid"] or record["kind"] == "summary":
            done[(record["kind"], record["key"])] = record.get("result")

    def judge(kind, key, instruction, material, cap, local):
        if (kind, key) in done:
            return done[kind, key]
        chat = messages(instruction, args.task_description, material)
        size = prompt_length(tokenizer, chat)
        if size + cap > args.context_limit:
            raise ValueError(f"{kind} {key}: {size} input + {cap} reserved exceeds {args.context_limit}")
        response = call_model(model=args.model, messages=chat, temperature=0, max_tokens=cap,
                              api_base=args.api_base, api_key=args.api_key, num_retries=0,
                              extra_body={"chat_template_kwargs": {"enable_thinking": True}})
        choice = response.choices[0]
        answer = choice.message.content
        record = dict(kind=kind, key=key, signature=signature, model=args.model, valid=False,
                      raw=answer, finish_reason=choice.finish_reason, **local)
        try:
            if choice.finish_reason != "stop":
                raise ValueError(f"finish_reason={choice.finish_reason}")
            record["result"] = validate_answer(kind, answer, material)
            record["valid"] = True
        except (ValueError, TypeError, KeyError) as error:
            record["error"] = str(error)
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        stream.flush()
        if not record["valid"] and kind != "summary":
            raise ValueError(f"Invalid {kind} {key}: {record['error']}; raw answer saved")
        return record.get("result")

    summaries = {}
    for candidate, origin in zip(candidates, origins):
        key = (candidate["method"], candidate["version"])
        summary = judge("summary", json.dumps(key), SUMMARY_PROMPT, candidate["source"],
                        SUMMARY_OUTPUT, dict(candidate=origin, protocol=protocol))
        if summary is not None:
            summaries[key] = summary
    if not summaries:
        raise ValueError("No valid summaries to group")
    for seed in SEEDS:
        mapping, material = grouping_input(summaries, seed)
        judge("grouping", seed, GROUP_PROMPT, material, GROUP_OUTPUT, dict(mapping=mapping))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--run", action="store_true")
    parser.add_argument("--task", required=True, help="Archive domain ID")
    parser.add_argument("--task-description", required=True, help="Neutral task goal for the judge")
    parser.add_argument("--token-budget", type=int, required=True)
    parser.add_argument("--run-dir", nargs=2, action="append", required=True, metavar=("LABEL", "PUBLIC_RUN"))
    parser.add_argument("--output", type=Path, help="Local strategy_comparison.jsonl (required by --run)")
    parser.add_argument("--model", default=os.getenv("HYPERAGENTS_MODEL"))
    parser.add_argument("--tokenizer", default=os.getenv("HYPERAGENTS_TOKENIZER_PATH"))
    parser.add_argument("--context-limit", type=int, default=os.getenv("HYPERAGENTS_MAX_MODEL_LEN"))
    args = parser.parse_args()
    args.api_base = os.getenv("HYPERAGENTS_API_BASE")
    args.api_key = os.getenv("HYPERAGENTS_API_KEY") or os.getenv("LITELLM_KEY") or "EMPTY"
    if not args.tokenizer or not args.model or (args.context_limit or 0) <= 0 or args.token_budget <= 0:
        parser.error("Supply a model, local tokenizer, context limit and positive token budget")
    if args.run and (not args.api_base or not args.output):
        parser.error("--run requires HYPERAGENTS_API_BASE and --output")
    if (len(args.run_dir) < 2 or len({label for label, _ in args.run_dir}) != len(args.run_dir)
            or len({Path(p).resolve() for _, p in args.run_dir}) != len(args.run_dir)):
        parser.error("Supply at least two distinct method labels and run directories")
    candidates = []
    for label, directory in args.run_dir:
        candidates.extend(collect(label, Path(directory).resolve(), args.task, args.token_budget))
    if not candidates:
        parser.error("All methods have zero eligible candidates; there are no strategies to group")

    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(args.tokenizer, local_files_only=True)
    sizes = [prompt_length(tokenizer, messages(SUMMARY_PROMPT, args.task_description, c["source"]))
             for c in candidates]
    print(f"{len(sizes)} summaries + {len(SEEDS)} groupings; summary input tokens {min(sizes)}..{max(sizes)}")
    if max(sizes) + SUMMARY_OUTPUT > args.context_limit:
        parser.error("A complete summary request exceeds the context limit")
    if args.run:
        from measurement.fm_client import completion
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("a+", encoding="utf-8") as stream, TemporaryDirectory() as tmp:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Judge calls must never be charged to an archived search.
            os.environ[TOKEN_LOG_PATH_ENV] = str(Path(tmp) / "judge_usage.jsonl")
            do_judgments(args, candidates, tokenizer, stream, completion)
        print(f"Saved the summaries and {len(SEEDS)} groupings to {args.output}")


if __name__ == "__main__":
    main()
