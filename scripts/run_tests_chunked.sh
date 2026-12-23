#!/usr/bin/env bash
# Run the test suite as independent processes, one per tests/ subdirectory,
# with library2 and the ~1300 files directly under tests/ in four slices each.
#
# Why not one `pytest`: the suite starts real background workers (metadata,
# artwork, video repair) and shares one asyncio loop through
# utils.async_helpers. State a file leaves behind has repeatedly wedged a later
# file that passes on its own, and once --timeout breaks such a test the shared
# loop stays broken, so every later test using it errors too. One run then
# reports dozens of failures that are neither real nor reproducible. Separate
# processes cannot leak into each other, and the whole suite still finishes in
# about the same wall time.
#
#   scripts/run_tests_chunked.sh              every chunk, one after another
#   SHARD=2/4 scripts/run_tests_chunked.sh    the second of four parts
#   ... --list                                only say what would run
#
# GitHub runs the parts side by side on their own machines
# (.github/workflows/python-tests.yml): in one job the suite had grown past two
# hours and runs were cut off at the limit. Every chunk is in exactly one part,
# tests/test_ci_runs_every_test.py checks it.
#
# Exit code is the worst of the chunks. Each chunk prints its own summary line.
set -uo pipefail
cd "$(dirname "$0")/.."
export LC_ALL=C

# CI has the venv on PATH as `python`; locally point PYTHON at .venv/bin/python
PYTHON="${PYTHON:-python}"
PYTEST=("$PYTHON" -m pytest -q -p no:cacheprovider)

# seconds the long chunks take on GitHub (Dec 2026), a minute for the rest. only
# used to give every part about the same work: an old number makes one part
# longer, it never leaves a test out
declare -A seconds=(
    [tests/library2/]=2300 [tests/*.py]=2900 [tests/video/]=720
    [tests/player/]=210 [tests/playlists/]=210 [tests/imports/]=190
    [tests/discovery/]=155 [tests/downloads/]=150 [tests/repair_jobs/]=110
    [tests/subsonic/]=100 [tests/sample/]=100 [tests/games/]=100
)
# these are too long for one process of their own machine: this many slices each
declare -A slices=([tests/library2/]=4 [tests/*.py]=4)

# one line per chunk: seconds, folder, slice
chunks=()
for d in tests/*/ 'tests/*.py'; do
    case "$d" in
        */__pycache__/|tests/data/|tests/support/|tests/static/) continue ;;
    esac
    n=${slices[$d]:-1}
    for ((i = 1; i <= n; i++)); do
        chunks+=("$(( ${seconds[$d]:-60} / n )) $d $i/$n")
    done
done

# SHARD=k/n: the longest chunk first, always onto the part with the least work
if [ -n "${SHARD:-}" ]; then
    if ! [[ "$SHARD" =~ ^([1-9][0-9]*)/([1-9][0-9]*)$ ]] || (( BASH_REMATCH[1] > BASH_REMATCH[2] )); then
        echo "SHARD is '$SHARD', it has to look like 2/4" >&2
        exit 2
    fi
    part=${BASH_REMATCH[1]} parts=${BASH_REMATCH[2]}
    declare -A mine=()
    load=()
    for ((p = 1; p <= parts; p++)); do load[p]=0; done
    while IFS= read -r chunk; do
        least=1
        for ((p = 2; p <= parts; p++)); do
            if (( load[p] < load[least] )); then least=$p; fi
        done
        (( load[least] += ${chunk%% *} ))
        if (( least == part )); then mine["$chunk"]=1; fi
    done < <(printf '%s\n' "${chunks[@]}" | sort -k1,1nr -k2)
    kept=()
    for chunk in "${chunks[@]}"; do
        if [ -n "${mine[$chunk]:-}" ]; then kept+=("$chunk"); fi
    done
    if [ ${#kept[@]} -eq 0 ]; then
        echo "nothing to run in part $SHARD" >&2   # a green job that tested nothing
        exit 2
    fi
    chunks=("${kept[@]}")
fi

worst=0
run() {
    local label="$1"; shift
    local out status
    out=$("${PYTEST[@]}" "$@" 2>&1)
    status=$?
    # pytest's own summary, not the last line: a worker a test left running can
    # log after pytest ends, and on Dec 6 sixty lines of that hid which test
    # failed in a whole slice
    local summary
    summary=$(grep -E '[0-9]+ (passed|failed|error)' <<<"$out" | tail -n 1)
    printf '%-34s %s\n' "$label" "${summary:-$(tail -n 1 <<<"$out")}"
    if [ "$status" -ne 0 ] && [ "$status" -ne 5 ]; then   # 5 = no tests collected
        printf '%s\n' "$out" | grep -E '^(FAILED|ERROR) ' | head -n 40
        # the failure detail sits above the short summary; the tail can be noise
        printf '%s\n' "$out" | sed -n '/= FAILURES =\|= ERRORS =/,/short test summary/p' | tail -n 80
        # python itself crashed (exit 139): its own report says where, nothing else does
        printf '%s\n' "$out" | sed -n '/Fatal Python error/,$p' | head -n 150
        printf '%-34s exit %s\n' "$label" "$status"
        worst=1
    fi
}

for chunk in "${chunks[@]}"; do
    read -r _ where slice <<<"$chunk"
    i=${slice%/*} n=${slice#*/}
    if [ "$n" = 1 ]; then
        label="$where"
        what=("$where")
    else
        label="$where [$slice]"
        if [ "$where" = 'tests/*.py' ]; then
            mapfile -t files < <(ls tests/*.py | sort)
        else
            mapfile -t files < <(find "$where" -name 'test_*.py' -o -name '*_test.py' | sort)
        fi
        size=$(( (${#files[@]} + n - 1) / n ))
        what=("${files[@]:$(( (i - 1) * size )):$size}")
        [ ${#what[@]} -eq 0 ] && continue
    fi
    if [ "${1:-}" = --list ]; then
        printf '%s\t%s\n' "$label" "${what[*]}"
    else
        run "$label" "${what[@]}"
    fi
done

exit "$worst"
