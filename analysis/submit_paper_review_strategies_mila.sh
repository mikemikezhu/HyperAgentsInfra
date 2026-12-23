#!/bin/bash
set -euo pipefail

: "${LITELLM_KEY:?Export your Mila API key as LITELLM_KEY before submitting}"
base=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
export STRATEGY_DIR="$base/experiments/analysis/paper-review-strategies-192m"
mkdir -p "$STRATEGY_DIR"

exec sbatch --parsable --job-name=ha-strategies --partition=unkillable-cpu \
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
    local profile=$1 archive=$2 model=qwen38-flash-next-fp8-cairn
    printf 'experiments/paper-review-%s-%s/%s/generate_paper_review_%s_%s_long_run1' \
        "$profile" "$model" "$archive" "${profile//-/_}" "${model//-/_}"
}

ha_archive=outputs-before-e0426e4-20261130T060557580528576Z
gvf_archive=outputs-before-c345184-20261126T235910948408914Z

exec "$HOME/venv/bin/python" -Bu HyperAgentsInfra/analysis/compare_agent_strategies.py \
    --run --task paper_review \
    --task-description 'review a submitted paper and produce an accept or reject verdict' \
    --token-budget 192000000 --model 'openai/Qwen/Qwen3.8-Flash-Next-FP8' \
    --tokenizer "$PWD/tokenizers/Qwen3.8-Flash-Next-FP8" --context-limit 262144 \
    --run-dir 'Original HyperAgents' "$(run_dir original-full "$ha_archive")" \
    --run-dir 'Compressed HyperAgents' "$(run_dir original-compressed10 "$ha_archive")" \
    --run-dir 'GVF-HA' "$(run_dir gvf_lambda5_sibling0 "$gvf_archive")" \
    --run-dir 'GVF-MAP-HA' "$(run_dir gvf_map source/outputs)" \
    --output "$STRATEGY_DIR/results.jsonl"
JOB
