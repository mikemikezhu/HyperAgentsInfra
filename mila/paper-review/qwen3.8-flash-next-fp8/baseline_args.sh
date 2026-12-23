# Keep the trailing Python option separate from the profile, phase and job ID.
baseline_args=()
profile_prefix=""
if (( $# >= 2 )) && [[ "${@: -2:1}" == --run_baseline ]]; then
    baseline_args=("${@: -2}")
    [[ "${baseline_args[1]}" == no_selfimprove ]] || { echo "Expected --run_baseline no_selfimprove" >&2; exit 2; }
    profile_prefix="fixed-"
    set -- "${@:1:$#-2}"
fi
