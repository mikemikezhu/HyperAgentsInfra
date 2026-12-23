#!/bin/bash
set -euo pipefail

: "${LITELLM_KEY:?Export your Mila API key as LITELLM_KEY before submitting}"
base=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
export STRATEGY_DIR="$base/experiments/analysis/imo-grading-strategies-192m"
mkdir -p "$STRATEGY_DIR"

exec sbatch --parsable --job-name=ha-imo-strategies --partition=unkillable-cpu \
    --ntasks=1 --cpus-per-task=1 --mem=6G --time=03:00:00 \
    --chdir="$base" --output="$STRATEGY_DIR/slurm-%j.out" --export=ALL <<'JOB'
#!/bin/bash
set -euo pipefail

export HYPERAGENTS_API_BASE="http://cn-d003.server.mila.quebec:8080/v1"
export HYPERAGENTS_API_KEY="$LITELLM_KEY"
export HYPERAGENTS_SOURCE_DIR="$PWD/HyperAgents-gvf-map-remote-api"
export LITELLM_LOCAL_MODEL_COST_MAP=True
export TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1

run_dir() {
    local profile=$1 model=qwen38-flash-next-fp8-cairn
    printf 'experiments/imo-grading-%s-%s/source/outputs/generate_imo_grading_%s_%s_long_run1' \
        "$profile" "$model" "${profile//-/_}" "${model//-/_}"
}

exec "$HOME/venv/bin/python" -Bu HyperAgentsInfra/analysis/compare_agent_strategies.py \
    --run --task imo_grading \
    --task-description 'grade a student’s olympiad math solution using the given problem, reference solution and grading guidelines, and return incorrect, partial, almost, or correct' \
    --token-budget 192000000 --model 'openai/Qwen/Qwen3.8-Flash-Next-FP8' \
    --tokenizer "$PWD/tokenizers/Qwen3.8-Flash-Next-FP8" --context-limit 262144 \
    --run-dir 'Original HyperAgents' "$(run_dir original-full)" \
    --run-dir 'Compressed HyperAgents' "$(run_dir original-compressed10)" \
    --run-dir 'GVF-HA' "$(run_dir gvf_lambda5_sibling0)" \
    --run-dir 'GVF-MAP-HA' "$(run_dir gvf_map)" \
    --output "$STRATEGY_DIR/results.jsonl"
JOB
