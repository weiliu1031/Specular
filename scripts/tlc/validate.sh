#!/usr/bin/env bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
source "$PROJECT_ROOT/scripts/tlc/native_backend.sh" || exit 1
select_tlx "$PROJECT_ROOT" || exit 1
STATEDIR="$(mktemp -d)"
trap 'rm -rf "$STATEDIR"' EXIT

LOG_TO_FILE=false
PARALLEL=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN || echo 1)

function show_usage {
    echo "usage: validate.sh [-p <parallel>] [-l] -s <spec> -c <config> <trace files>">&2
}

function colored_text {
    color=$1
    text=$2

    case $color in
        "red")
            echo $"\033[0;31m$text\033[0m"
        ;;

        "green")
            echo "\033[0;32m$text\033[0m"
        ;;

        *)
            echo text
        ;;
    esac
}

function validate {
    local spec=$1 config=$2 tooldir=$3 log_to_file=$5 id=$6 trace=$7
    local statedir="$4/$id"
    local log=""

    if [ "${log_to_file}" = "true" ]; then
        log="$(dirname "${config}")/$(basename "${config%.*}").log"
        mkdir -p "$(dirname "${log}")"
    fi
    mkdir -p "${statedir}"

    local checker=("$TLX_BIN" check -tlc -workers 1 -config "$config" "$spec" -metadir "$statedir")
    set -o pipefail
    if [ "${log_to_file}" = "true" ]; then
        env JSON="${trace}" "${checker[@]}" 2>&1 | tee "${log}" | sed -nuE "s/<<\"Progress %:\", ([0-9]{1,2})>>$/${id} \1/p"
        local tlc_status=${PIPESTATUS[0]}
    else
        env JSON="${trace}" "${checker[@]}" 2>&1 | sed -nuE "s/<<\"Progress %:\", ([0-9]{1,2})>>$/${id} \1/p"
        local tlc_status=${PIPESTATUS[0]}
    fi

    if [ "${tlc_status}" -eq 0 ]; then
        echo "${id} 100"
    else
        echo "${id} -1"
    fi
}

function show_progress {
    p=0
    r=100
    total=${#trace_files[@]}
    pending=0
    running=0
    for i in ${!trace_files[@]}; do
        if [ "${result[$i]}" = "success" ] && [ "${printed[$i]}" = "" ]; then
            p=$((p+100))
            echo -e ${trace_files[$i]} "-" $(colored_text "green" "PASS") "\033[0K"
            printed[$i]="true"
        elif [ "${result[$i]}" = "fail" ] && [ "${printed[$i]}" = "" ]; then
            p=$((p+100))
            echo -e ${trace_files[$i]} "-" $(colored_text "red" "FAIL") "\033[0K"
            printed[$i]="true"
        elif [ "${result[$i]}" = "" ]; then
            p=$((p+progress[$i]))
            if [ $((progress[$i])) -gt 0 ]; then
                running=$((running+1))
            else 
                pending=$((pending+1))
            fi
        else 
            p=$((p+100))
        fi 
    done
    if [ $((running+pending)) -gt 0 ]; then 
        bar_len=$(($(tput cols) - 45))
        p=$((p/total))
        p_bar=$((p*bar_len/100))
        r_bar=$((bar_len-p_bar))
        completed=$(printf "%${p_bar}s" | tr " " "#")
        remaining=$(printf "%${r_bar}s" | tr " " ".")
        
        echo -ne "  [${completed}${remaining}] running: ${running} pending: $((pending)) progress: ${p}%\r"
    fi
}

while getopts :hls:c:p: flag
do
    case "${flag}" in
        s) SPEC=${OPTARG};;
        c) CONFIG=${OPTARG};;
        l) LOG_TO_FILE=true;;
        p) PARALLEL=${OPTARG};;
        h|*) show_usage; exit 1;; 
    esac
done

shift $(($OPTIND -1))
trace_files=("$@")
printed=()
progress=()
result=()

if [ ! "$SPEC" ] || [ ! "$CONFIG" ] || [ ! "$trace_files" ] 
then
    show_usage
    exit 1
fi

echo "spec: ${SPEC}"
echo "config: ${CONFIG}"

total=${#trace_files[@]}
SECONDS=0

export TLX_BIN
export -f validate
while read line; do
    tokens=(${line// / })
    id=${tokens[0]}
    p=${tokens[1]}
    progress[$id]=$p
    if [ "${p}" = 100 ] && [ "${result[$id]}" = "" ]; then
        result[$id]="success"
        show_progress
    elif [ "${p}" = -1 ] && [ "${result[$id]}" = "" ]; then
        result[$id]="fail"
        show_progress
    fi

    if [ "${SECONDS}" -ge 2 ]; then
        show_progress
        SECONDS=0
    fi    
done < \
<(for i in ${!trace_files[@]}; do 
    progress[$i]=0
    printf '%s\0%s\0' "$i" "${trace_files[$i]}"
done | \
xargs -0 -n 2 -P "$PARALLEL" bash -c 'validate "$@"' _ "$SPEC" "$CONFIG" "$TOOLDIR" "$STATEDIR" "$LOG_TO_FILE")


passed=0
for s in ${result[@]}; do
    if [ "$s" = "success" ]; then 
        passed=$((passed+1))
    fi
done

echo -e "$passed of $total trace(s) passed"

if [ $passed -lt $total ]; then 
    exit 1
fi
