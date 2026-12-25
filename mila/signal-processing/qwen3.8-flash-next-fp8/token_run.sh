#!/bin/bash
#SBATCH --job-name=ha-signal-processing-token-cairn
#SBATCH --partition=unkillable-cpu
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=8G
#SBATCH --time=1-12:00:00
#SBATCH --output=%x-%j.out

set -euo pipefail
readonly infra_root="${SLURM_SUBMIT_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)}"
readonly task_dir="$infra_root/mila/signal-processing/qwen3.8-flash-next-fp8"
exec "$task_dir/../../paper-review/qwen3.8-flash-next-fp8/token_run.sh" --task-dir "$task_dir" "$@"
