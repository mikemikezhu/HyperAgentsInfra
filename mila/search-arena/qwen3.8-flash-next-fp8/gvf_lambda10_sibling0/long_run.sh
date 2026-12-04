#!/bin/bash
#SBATCH --job-name=ha-search-arena-gvf_lambda10_sibling0-cairn
#SBATCH --partition=unkillable-cpu
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --time=12:00:00
#SBATCH --output=%x-%j.out

set -euo pipefail
# Submit one explicit segment from the Infra repository root.
readonly launcher_path="${SLURM_SUBMIT_DIR:?Submit from the HyperAgentsInfra root}/mila/search-arena/qwen3.8-flash-next-fp8/launcher.sh"
exec "$launcher_path" gvf_lambda10_sibling0 "$@"
