#!/bin/bash
#SBATCH --job-name=ha-signal-processing-original-compressed10-cairn
#SBATCH --partition=unkillable-cpu
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=8G
#SBATCH --time=1-12:00:00
#SBATCH --output=%x-%j.out

set -euo pipefail
readonly launcher_path="${SLURM_SUBMIT_DIR:?Submit from the HyperAgentsInfra root}/mila/signal-processing/qwen3.8-flash-next-fp8/launcher.sh"
exec "$launcher_path" --token-run original-compressed10 "$@"
