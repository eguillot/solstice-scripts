#!/bin/sh
# Entry point of the solstice-noble-arm64 image. Embree, oneTBB and the Star
# libraries are compiled with -march=armv8.4-a+fp16+dotprod by default (Apple M1
# and later, Neoverse V1/N2). On an older core such as the Neoverse N1
# (AWS Graviton2) or the Cortex-A76 (Raspberry Pi 5), Solstice could stop on
# SIGILL ("Illegal instruction"). Check the features the kernel reports first,
# then run the requested command.
#
# The required features are listed in $required, written by the Dockerfile only
# for the default CPU_FLAGS; an image built with other CPU_FLAGS has no list
# and runs without the check.
#
# Set SOLSTICE_SKIP_CPU_CHECK=1 to bypass the check, e.g. to copy the archive
# out of the image on an older machine.
set -eu

required=/usr/local/share/solstice-arm64/cpu-features

if [ "${SOLSTICE_SKIP_CPU_CHECK:-0}" != 1 ] && [ -r "$required" ]; then
    features=$(grep -m1 '^Features' /proc/cpuinfo 2>/dev/null || true)
    missing=""
    for f in $(cat "$required"); do
        case " ${features#*:} " in
            *" ${f} "*) ;;
            *) missing="${missing} ${f}" ;;
        esac
    done
    if [ -n "${missing}" ]; then
        part=$(grep -m1 '^CPU part' /proc/cpuinfo 2>/dev/null | cut -d: -f2- || true)
        cat >&2 <<MSG
solstice-noble-arm64: this CPU lacks${missing}.
  CPU part seen by the container:${part:- unknown}
  The image is compiled for Armv8.4-A with FP16 and dot product (Apple M1 or
  later, AWS Graviton3/4, Neoverse V1/V2/N2) and would crash with
  "Illegal instruction". Rebuild with e.g.
  --build-arg CPU_FLAGS="-march=armv8.2-a+fp16+dotprod" for a Neoverse N1 or a
  Cortex-A76. See solstice-build/README-arm64.md.
  Set SOLSTICE_SKIP_CPU_CHECK=1 to run anyway.
MSG
        exit 132
    fi
fi

if [ $# -eq 0 ]; then
    set -- bash
fi
exec "$@"
