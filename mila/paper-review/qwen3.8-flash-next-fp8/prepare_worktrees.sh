#!/bin/bash
set -euo pipefail

# Run on Mila after fetching the reviewed adaptation commits. Never reset existing worktrees.
readonly script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly repo="${HYPERAGENTS_SOURCE_REPO:-$HOME/scratch/HyperAgents/HyperAgents}"
readonly experiment_root="${HYPERAGENTS_EXPERIMENT_ROOT:-$HOME/scratch/HyperAgents/experiments}"
task_dir="$script_dir"
if [[ "${1:-}" == --task-dir ]]; then
    task_dir="$(cd -- "${2:?missing task directory}" && pwd)"
    shift 2
fi
readonly task_dir
readonly task_slug="$(basename -- "$(dirname -- "$task_dir")")"
source "$task_dir/task.env"
source "$task_dir/source_shas.env"
source "$script_dir/baseline_args.sh"
(( $# <= 1 )) || { echo "Usage: $0 [profile] [--run_baseline no_selfimprove]" >&2; exit 2; }
readonly requested_profile="${1:-}"

: "${COMMON_BASE_SHA:?Fill the reviewed main adaptation commit}"
: "${GVF_SHA:?Fill the reviewed GVF adaptation commit}"
: "${STRUCTURED_HISTORY_SHA:?Fill the reviewed structured-history adaptation commit}"

for script in "$task_dir"/*/long_run.sh; do
    profile="$(basename -- "$(dirname -- "$script")")"
    [[ -z "$requested_profile" || "$profile" == "$requested_profile" ]] || continue
    case "$profile" in
        original-full|original-compressed10) revision="$COMMON_BASE_SHA" ;;
        structured_history) revision="$STRUCTURED_HISTORY_SHA" ;;
        gvf_map) revision="${GVF_MAP_SHA:?Pin the reviewed multi-task MAP commit first}" ;;
        map_only) revision="${MAP_SHA:?Pin the reviewed MAP-Only commit first}" ;;
        gvf_*) revision="$GVF_SHA" ;;
        *) echo "ERROR: unknown profile: $profile" >&2; exit 1 ;;
    esac
    if [[ ! "$revision" =~ ^[0-9a-f]{40}$ ]]; then
        echo "ERROR: source pins must be full commit SHAs" >&2
        exit 1
    fi
    git -C "$repo" cat-file -e "${revision}^{commit}"
    source_path="$experiment_root/${task_slug}-${profile_prefix}${profile}-qwen38-flash-next-fp8-cairn/source"
    if [[ -e "$source_path" ]]; then
        if [[ "$(git -C "$source_path" rev-parse --show-toplevel)" != "$(realpath "$source_path")" ||
              "$(git -C "$source_path" rev-parse HEAD)" != "$revision" ||
              -n "$(git -C "$source_path" status --porcelain)" ]]; then
            echo "ERROR: existing source must be a clean worktree at $revision: $source_path" >&2
            exit 1
        fi
        if git -C "$source_path" symbolic-ref -q HEAD >/dev/null; then
            echo "ERROR: experiment source must be detached: $source_path" >&2
            exit 1
        fi
    else
        mkdir -p "$(dirname -- "$source_path")"
        git -C "$repo" worktree add --detach "$source_path" "$revision"
    fi
    mkdir -p "$source_path/outputs"
    printf 'PREPARED: %s -> %s\n' "${profile_prefix}${profile}" "$revision"
done

printf 'MILA_CAIRN_WORKTREES_PREPARED; existing outputs were preserved.\n'
