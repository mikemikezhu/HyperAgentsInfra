# Shared GVF-MAP launch path; task launchers retain their model/resource settings.
configure_map_profile() {
    worktree_path="$experiment_root/${map_task}-gvf_map-qwen38/source"
    expected_source_sha="${GVF_MAP_SHA:?Pin the reviewed multi-task GVF-MAP commit first}"
    run_id="${map_domain}_gvf_map_qwen38_smoke5"
    train_eval_samples=10
    val_eval_samples=50
    sampling_mode=random_per_gen
    vllm_port="$map_port"
    use_gvf=0
    skip_staged_eval=1
}

check_map_phase() {
    case "$phase" in
        long-run-start)
            [[ ! -e "$run_output" && ! -e "$private_output" ]] || {
                echo "ERROR: GVF-MAP start output already exists; use long-run-resume." >&2; exit 1;
            }
            ;;
        long-run-resume)
            [[ -f "$private_output/state.json" ]] || { echo "ERROR: GVF-MAP state missing." >&2; exit 1; }
            ;;
        long-run-recover|map-smoke) ;;
        *) echo "ERROR: gvf_map supports map-smoke, long-run-start, long-run-resume and long-run-recover." >&2; exit 2 ;;
    esac
}

run_map_experiment() {
    map_args=(
        --output_dir "$run_output"
        --apptainer_image "$HYPERAGENTS_APPTAINER_IMAGE"
        --domain "$map_domain" --eval_subset "$map_eval_subset" --seed "$eval_seed_base" --eval_workers 8
        --islands 2 --steps_per_round 5 --capacity 8 --reevaluations 1
        --alpha 0.2 --beta 0.1 --max_questions 4 --max_features 2 --max_options 3
        --lineage_depth 3 --migrants 1 --train_samples 10 --val_samples 50
        --test_samples 50 --test_repeats 3 --stop_token_budget 192000000
        --token_checkpoints "${token_budgets[@]}"
        --hour_checkpoints "${search_hour_checkpoints[@]}"
    )
    if [[ "$token_mode" == true ]]; then
        map_args+=(--stop_token_budget "$stop_token_budget" --token_checkpoints "${checkpoint_budgets[@]}")
        run_token_search
        exit 0
    fi
    if [[ "$phase" == map-smoke ]]; then
        map_args+=(--steps_per_round 1 --capacity 2 --train_samples 2 --val_samples 2
                   --test_samples 2 --test_repeats 1 --stop_token_budget 6000000
                   --token_checkpoints 1000000 3000000 6000000)
        "$VIRTUAL_ENV/bin/python" generate_map_loop.py "${map_args[@]}" --max_rounds_this_job 1
        "$VIRTUAL_ENV/bin/python" generate_map_loop.py "${map_args[@]}"
    else
        "$VIRTUAL_ENV/bin/python" generate_map_loop.py "${map_args[@]}" --max_rounds_this_job 1
    fi
    "$VIRTUAL_ENV/bin/python" - "$private_output/state.json" <<'PY'
import json, sys
state = json.load(open(sys.argv[1]))
print('GVF_MAP_STATUS:', state['status'], 'round:', state['round'], 'attempts:', state['attempts'])
if state['status'] == 'finished':
    pending = [key for key, value in state['checkpoints'].items() if value['test_status'] == 'pending']
    if pending:
        raise SystemExit('Held-out tests incomplete; resume the same run: ' + ', '.join(pending))
PY
    [[ -z "$(git -C "$worktree_path" status --porcelain)" ]] || {
        echo "ERROR: source worktree changed." >&2; exit 1;
    }
    exit 0
}
