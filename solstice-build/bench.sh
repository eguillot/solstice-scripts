#!/bin/sh
# Benchmark Solstice Docker images on this machine.
#
#   solstice-build/bench.sh [options] IMAGE...
#
# For every IMAGE, thread count and OpenMP/NUMA setting, run
#   solstice -t THREADS -D 0,75 -n SAMPLES -R yaml/test01_receiver.yaml yaml/test01.yaml
# in Solstice's source directory inside the image (Star-Build installs it in
# /usr/local/src/solstice) REPS times, and report the median wall time of the
# solstice process (container start-up excluded).
#
# Options:
#   -n SAMPLES   Monte-Carlo samples (default 1000000)
#   -r REPS      repetitions per case, median reported (default 3)
#   -t "T1 T2"   thread counts (default: physical cores, then logical CPUs)
#   -c "C1 C2"   settings among the following (default "default bind", plus
#                "interleave bind+interleave" with more than one NUMA node):
#                  default          no OpenMP or NUMA variable
#                  bind             OMP_PROC_BIND=spread OMP_PLACES=cores
#                  interleave       numactl --interleave=all
#                  bind+interleave  both
#   -y FILE.yaml use this scene instead of yaml/test01.yaml; its receivers are
#                read from FILE_receiver.yaml in the same directory
#   -o DIR       output directory (default bench-HOST-DATE)
#
# Writes DIR/results.csv (one line per run), DIR/summary.md (medians and
# speed-up against the first IMAGE) and DIR/*.out (Solstice output of the
# last repetition, to compare the estimates between images).
#
# Examples:
#   solstice-build/bench.sh solstice-noble solstice-noble-avx2 solstice-noble-avx2-lto
#   solstice-build/bench.sh -c "default bind interleave bind+interleave" -t "6 12 24" solstice-noble-avx2
set -eu

samples=1000000
reps=3
threads=""
configs=""
outdir=""
scene=""

usage() {
    sed -n '2,/^set -eu/p' "$0" | sed '$d; s/^# \{0,1\}//'
    exit "${1:-0}"
}

while getopts n:r:t:c:y:o:h opt; do
    case "${opt}" in
        n) samples=${OPTARG} ;;
        r) reps=${OPTARG} ;;
        t) threads=${OPTARG} ;;
        c) configs=${OPTARG} ;;
        y) scene=${OPTARG} ;;
        o) outdir=${OPTARG} ;;
        h) usage 0 ;;
        *) usage 1 >&2 ;;
    esac
done
shift $((OPTIND - 1))
[ $# -ge 1 ] || usage 1 >&2

logical=$(getconf _NPROCESSORS_ONLN)
physical=$(lscpu -p=core,socket 2>/dev/null | grep -v '^#' | sort -u | wc -l)
[ "${physical}" -ge 1 ] || physical=${logical}
numa_nodes=$(lscpu 2>/dev/null | sed -n 's/^NUMA node(s): *//p')
: "${numa_nodes:=1}"

if [ -z "${threads}" ]; then
    threads=${physical}
    [ "${logical}" -ne "${physical}" ] && threads="${physical} ${logical}"
fi
if [ -z "${configs}" ]; then
    configs="default bind"
    [ "${numa_nodes}" -gt 1 ] && configs="${configs} interleave bind+interleave"
fi
: "${outdir:=bench-$(hostname -s)-$(date +%Y%m%d-%H%M%S)}"
mkdir -p "${outdir}"
outdir=$(cd "${outdir}" && pwd)

# Scene: the image's own test01, or a host file mounted read-only on /scene.
mount=""
if [ -n "${scene}" ]; then
    [ -f "${scene}" ] || { echo "bench.sh: no such scene ${scene}" >&2; exit 1; }
    sdir=$(cd "$(dirname "${scene}")" && pwd)
    sbase=$(basename "${scene}" .yaml)
    [ -f "${sdir}/${sbase}_receiver.yaml" ] \
        || { echo "bench.sh: missing ${sdir}/${sbase}_receiver.yaml" >&2; exit 1; }
    mount="-v ${sdir}:/scene:ro"
    workdir=/scene
    yaml="${sbase}.yaml"
    receiver="${sbase}_receiver.yaml"
else
    workdir=/usr/local/src/solstice
    yaml=yaml/test01.yaml
    receiver=yaml/test01_receiver.yaml
fi

model=$(grep -m1 '^model name' /proc/cpuinfo | cut -d: -f2- | sed 's/^ *//')
{
    echo "# Solstice benchmark on $(hostname -s)"
    echo
    echo "- CPU: ${model}; ${physical} physical cores, ${logical} logical CPUs, ${numa_nodes} NUMA node(s)"
    echo "- CPU flags: $(grep -m1 '^flags' /proc/cpuinfo | grep -o -w -E 'avx2|fma|avx512f' | sort -u | tr '\n' ' ')"
    echo "- Kernel: $(uname -r); date: $(date -Iseconds)"
    echo "- Command: solstice -t THREADS -D 0,75 -n ${samples} -R ${receiver} ${yaml}"
    echo "- Median of ${reps} runs, wall time of the solstice process in seconds"
    echo
} > "${outdir}/summary.md"
cat "${outdir}/summary.md"

echo "image,threads,config,rep,seconds" > "${outdir}/results.csv"

# The timed part runs inside the container: no Docker start-up in the figure.
# Positional parameters of the inner shell are the optional numactl wrapper.
inner='cd "$WORKDIR" || exit 1
s=$(date +%s.%N)
"$@" solstice -t "$T" -D 0,75 -n "$N" -R "$RECEIVER" "$YAML" > /tmp/solstice.out || exit 1
e=$(date +%s.%N)
cp /tmp/solstice.out "/bench/$TAG.out"
echo "$s $e" | awk "{printf \"%.3f\n\", \$2 - \$1}"'

# case_times IMAGE THREADS CONFIG: the recorded times of one case, exact match.
case_times() {
    awk -F, -v i="$1" -v t="$2" -v c="$3" '$1 == i && $2 == t && $3 == c {print $5}' \
        "${outdir}/results.csv"
}

median() {
    sort -n | awk '{v[NR] = $1} END {
        if (NR == 0) exit 1
        if (NR % 2) print v[(NR + 1) / 2]; else printf "%.3f\n", (v[NR / 2] + v[NR / 2 + 1]) / 2 }'
}

run_case() { # image threads config rep
    image=$1; t=$2; config=$3; rep=$4
    case "${config}" in
        default) opts=""; wrapper="" ;;
        bind) opts="-e OMP_PROC_BIND=spread -e OMP_PLACES=cores"; wrapper="" ;;
        # set_mempolicy(2) is refused by Docker's default seccomp profile
        # unless the container holds CAP_SYS_NICE.
        interleave) opts="--cap-add SYS_NICE"; wrapper="numactl --interleave=all" ;;
        bind+interleave)
            opts="-e OMP_PROC_BIND=spread -e OMP_PLACES=cores --cap-add SYS_NICE"
            wrapper="numactl --interleave=all" ;;
        *) echo "bench.sh: unknown setting ${config}" >&2; exit 1 ;;
    esac
    tag="$(echo "${image}" | tr '/:' '__')-t${t}-${config}"
    # shellcheck disable=SC2086 # opts, mount and wrapper are word lists
    secs=$(docker run --rm ${opts} ${mount} -v "${outdir}:/bench" \
        -e T="${t}" -e N="${samples}" -e WORKDIR="${workdir}" \
        -e YAML="${yaml}" -e RECEIVER="${receiver}" -e TAG="${tag}" \
        "${image}" sh -c "${inner}" sh ${wrapper})
    if [ "${rep}" -gt 0 ]; then
        echo "${image},${t},${config},${rep},${secs}" >> "${outdir}/results.csv"
        printf '  %-28s t=%-3s %-16s rep %s: %ss\n' "${image}" "${t}" "${config}" "${rep}" "${secs}"
    fi
}

# Interleave the images inside each repetition so that a slow drift of the
# machine (temperature, other load) does not favour one image.
for image in "$@"; do
    docker image inspect "${image}" > /dev/null
    run_case "${image}" "${logical}" default 0   # warm-up, not recorded
done
for t in ${threads}; do
    for config in ${configs}; do
        for rep in $(seq 1 "${reps}"); do
            for image in "$@"; do
                run_case "${image}" "${t}" "${config}" "${rep}"
            done
        done
    done
done

{
    echo
    echo "| image | threads | setting | median (s) | Msamples/s | speed-up vs $1 |"
    echo "|---|---:|---|---:|---:|---:|"
    for t in ${threads}; do
        for config in ${configs}; do
            ref=$(case_times "$1" "${t}" "${config}" | median)
            for image in "$@"; do
                m=$(case_times "${image}" "${t}" "${config}" | median)
                awk -v i="${image}" -v t="${t}" -v c="${config}" -v m="${m}" -v r="${ref}" -v n="${samples}" \
                    'BEGIN {printf "| %s | %s | %s | %.3f | %.3f | %.3f |\n", i, t, c, m, n / m / 1e6, r / m}'
            done
        done
    done
} | tee -a "${outdir}/summary.md"
echo
echo "bench.sh: results in ${outdir}/"
