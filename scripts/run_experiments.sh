#!/usr/bin/env bash
#
# Run the ODL experiments.
#
# Supported targets:
#   pulp_open : generate the application with MATCH, build with the PULP SDK
#               rules, and run it in GVSoC.
#   GAP9      : generate the application with MATCH, build with the GAP9 SDK
#               CMake flow, and run it on GAP9.
#
# The script can be invoked from any directory; all paths are resolved relative
# to the repository root (the parent of this scripts/ directory).
#
# Optional environment overrides:
#   TARGETS="pulp_open"             targets to run (space-separated)
#   MODELS="kws vww imcls"          models to run
#   DIRECTIONS="fw bw"              graph directions to run
#   PULP_OPEN_RESULTS_DIR=<dir>     where pulp_open logs/build snapshots go
#   GAP9_RESULTS_DIR=<dir>          where GAP9 logs/build snapshots go
#   PYTHON_BIN=python3              Python interpreter for MATCH

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

MATCH_DIR="$REPO_ROOT/match"
PULP_OPEN_BUILD_DIR="$MATCH_DIR/test/builds/last_build"
PULP_OPEN_RESULTS_DIR="${PULP_OPEN_RESULTS_DIR:-$REPO_ROOT/results/pulp_open}"
GAP9_RESULTS_DIR="${GAP9_RESULTS_DIR:-$REPO_ROOT/results/gap9}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

setup_match_env() {
    # Equivalent to match/sourceme.sh, but without requiring a cd into match/.
    export TVM_HOME="$MATCH_DIR/match-tvm"
    export PYTHONPATH="$TVM_HOME/python:$MATCH_DIR/zigzag:${PYTHONPATH:-}"
}

setup_pulp_open_env() {
    # Toolchain: use an existing environment variable, or the extracted archive
    # in the repository root (see README).
    if [ -z "${PULP_RISCV_GCC_TOOLCHAIN:-}" ] && \
       [ -d "$REPO_ROOT/v1.0.16-pulp-riscv-gcc-ubuntu-18" ]; then
        export PULP_RISCV_GCC_TOOLCHAIN="$REPO_ROOT/v1.0.16-pulp-riscv-gcc-ubuntu-18"
    fi

    if [ -f "$REPO_ROOT/pulp-sdk/configs/pulp-open.sh" ]; then
        # shellcheck source=/dev/null
        source "$REPO_ROOT/pulp-sdk/configs/pulp-open.sh"
    else
        echo "WARNING: $REPO_ROOT/pulp-sdk/configs/pulp-open.sh not found" >&2
    fi

    if [ -f "$REPO_ROOT/gvsoc/sourceme.sh" ]; then
        # shellcheck source=/dev/null
        source "$REPO_ROOT/gvsoc/sourceme.sh"
    else
        echo "WARNING: $REPO_ROOT/gvsoc/sourceme.sh not found" >&2
    fi
}

execute_gap_test() {
    local model=$1
    local target=$2
    local direction=$3
    local target_dir=$4

    local relay_file="$MATCH_DIR/test/models/odl/$model/model_graph_${direction}.relay"
    local params_file="$MATCH_DIR/test/models/odl/$model/model_params.txt"
    local out_dir="$GAP9_RESULTS_DIR/$model/$direction/$target_dir"

    echo "Executing GAP9 test for model: $model, direction: $direction"

    if [ ! -f "$relay_file" ]; then
        echo "ERROR: relay model not found: $relay_file" >&2
        return 1
    fi
    if [ ! -f "$params_file" ]; then
        echo "ERROR: parameters file not found: $params_file" >&2
        return 1
    fi

    mkdir -p "$out_dir"
    rm -f "$out_dir/codegen.log" "$out_dir/cmake.log" "$out_dir/clean.log" \
          "$out_dir/compilation.log" "$out_dir/run.log"

    echo "  relay:  $relay_file"
    echo "  output: $out_dir"

    echo -e "\033[34mGenerating application with MATCH...\033[0m"
    if ! (
        cd "$MATCH_DIR" || exit 1
        "$PYTHON_BIN" test/test_odl.py \
            --target "$target" \
            --relay_model "$relay_file" \
            --relay_params_filename "$params_file" \
            --executor graph
    ) > "$out_dir/codegen.log" 2>&1; then
        echo "ERROR: MATCH code generation failed (see $out_dir/codegen.log)" >&2
        return 1
    fi

    if [ ! -d "$PULP_OPEN_BUILD_DIR" ]; then
        echo "ERROR: generated build directory not found: $PULP_OPEN_BUILD_DIR" >&2
        return 1
    fi

    # Build and run from the new results directory. Copy the generated
    # application first, but drop any build artifacts/config copied from
    # match/test/builds/last_build so no stale paths from last_build leak in.
    rm -rf "$out_dir/app"
    cp -a "$PULP_OPEN_BUILD_DIR" "$out_dir/app"
    rm -rf "$out_dir/app/BUILD" "$out_dir/app/build"
    mkdir -p "$out_dir/app/build"

    (
        cd "$out_dir/app/build" || exit 1
        if ! cmake .. > "$out_dir/cmake.log" 2>&1; then
            echo "ERROR: cmake configure failed (see $out_dir/cmake.log)" >&2
            exit 1
        fi
        make clean > "$out_dir/clean.log" 2>&1 || true

        echo -e "\033[34mCompiling...\033[0m"
        if ! make all -j >> "$out_dir/compilation.log" 2>&1; then
            echo "ERROR: compilation failed (see $out_dir/compilation.log)" >&2
            exit 1
        fi

        echo -e "\033[33mRunning...\033[0m"
        if ! make run >> "$out_dir/run.log" 2>&1; then
            echo "ERROR: run failed (see $out_dir/run.log)" >&2
            exit 1
        fi
    ) || return 1
}

execute_pulp_open_test() {
    local model=$1
    local target=$2
    local direction=$3
    local target_dir=$4

    local relay_file="$MATCH_DIR/test/models/odl/$model/model_graph_${direction}.relay"
    local params_file="$MATCH_DIR/test/models/odl/$model/model_params.txt"
    local out_dir="$PULP_OPEN_RESULTS_DIR/$model/$direction/$target_dir"

    echo "Executing PULP Open test for model: $model, direction: $direction"

    if [ ! -f "$relay_file" ]; then
        echo "ERROR: relay model not found: $relay_file" >&2
        return 1
    fi
    if [ ! -f "$params_file" ]; then
        echo "ERROR: parameters file not found: $params_file" >&2
        return 1
    fi

    mkdir -p "$out_dir"
    rm -f "$out_dir/codegen.log" "$out_dir/clean.log" "$out_dir/compilation.log" "$out_dir/run.log"

    echo "  relay:  $relay_file"
    echo "  output: $out_dir"

    echo -e "\033[34mGenerating application with MATCH...\033[0m"
    if ! (
        cd "$MATCH_DIR" || exit 1
        "$PYTHON_BIN" test/test_odl.py \
            --target pulp_open \
            --relay_model "$relay_file" \
            --relay_params_filename "$params_file" \
            --executor graph
    ) > "$out_dir/codegen.log" 2>&1; then
        echo "ERROR: MATCH code generation failed (see $out_dir/codegen.log)" >&2
        return 1
    fi

    if [ ! -d "$PULP_OPEN_BUILD_DIR" ]; then
        echo "ERROR: generated build directory not found: $PULP_OPEN_BUILD_DIR" >&2
        return 1
    fi

    # Build and run from the new results directory, after removing any stale
    # BUILD artifacts copied from match/test/builds/last_build.
    rm -rf "$out_dir/build"
    cp -a "$PULP_OPEN_BUILD_DIR" "$out_dir/build"
    rm -rf "$out_dir/build/BUILD"

    (
        cd "$out_dir/build" || exit 1
        make clean > "$out_dir/clean.log" 2>&1 || true

        echo -e "\033[34mCompiling...\033[0m"
        if ! make all -j4 >> "$out_dir/compilation.log" 2>&1; then
            echo "ERROR: compilation failed (see $out_dir/compilation.log)" >&2
            exit 1
        fi

        echo -e "\033[33mRunning...\033[0m"
        if ! make run >> "$out_dir/run.log" 2>&1; then
            echo "ERROR: run failed (see $out_dir/run.log)" >&2
            exit 1
        fi
    ) || return 1
}

# Define test parameters (can be overridden via environment variables).
read -r -a models <<< "${MODELS:-kws vww imcls}"
read -r -a targets <<< "${TARGETS:-pulp_open}"
read -r -a directions <<< "${DIRECTIONS:-fw bw}"

# Map target names to directory names.
declare -A target_dirs
target_dirs["pulp_open"]="popen"
target_dirs["GAP9"]="gap"

if [ "${#targets[@]}" -gt 0 ]; then
    setup_match_env
fi

if [[ " ${targets[*]} " == *" pulp_open "* ]]; then
    setup_pulp_open_env
fi

if [[ " ${targets[*]} " == *" GAP9 "* ]] && [ -z "${GAP_SDK_HOME:-}" ]; then
    echo "WARNING: GAP_SDK_HOME is not set; GAP9 build may fail (source the GAP9 SDK environment first)" >&2
fi

status=0
for model in "${models[@]}"; do
    echo "# ${model^^} TESTS"
    for target in "${targets[@]}"; do
        echo "# ${target^^}"
        for direction in "${directions[@]}"; do
            if [ "$target" == "GAP9" ]; then
                echo "Executing GAP9 test for $model in $direction direction"
                execute_gap_test "$model" "$target" "$direction" \
                    "${target_dirs[$target]}" || status=1
            elif [ "$target" == "pulp_open" ]; then
                echo "Executing PULP Open test for $model in $direction direction"
                execute_pulp_open_test "$model" "$target" "$direction" \
                    "${target_dirs[$target]}" || status=1
            else
                echo "ERROR: unknown target: $target" >&2
                status=1
            fi
        done
    done
done

exit "$status"
