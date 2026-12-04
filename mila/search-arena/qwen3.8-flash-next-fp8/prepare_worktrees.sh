#!/bin/bash
set -euo pipefail
readonly task_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "$task_dir/../../paper-review/qwen3.8-flash-next-fp8/prepare_worktrees.sh" --task-dir "$task_dir" "$@"
