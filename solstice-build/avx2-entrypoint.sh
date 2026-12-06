#!/bin/sh
# Entry point of the solstice-noble-avx2 image. The Star libraries are compiled
# for x86-64-v3 (Haswell and later), so on a CPU, or a virtual CPU, without
# AVX2/FMA, Solstice would stop on SIGILL ("Illegal instruction"). Check the
# flags the kernel reports first, then run the requested command.
#
# Set SOLSTICE_SKIP_CPU_CHECK=1 to bypass the check, e.g. to copy the archive
# out of the image on an older machine.
set -eu

if [ "${SOLSTICE_SKIP_CPU_CHECK:-0}" != 1 ]; then
    flags=$(grep -m1 '^flags' /proc/cpuinfo 2>/dev/null || true)
    missing=""
    # avx2 and fma are the instructions the compiler uses most; bmi1, bmi2,
    # f16c, movbe and abm (lzcnt) complete the x86-64-v3 level.
    for f in avx2 fma bmi1 bmi2 f16c movbe abm; do
        case " ${flags#*:} " in
            *" ${f} "*) ;;
            *) missing="${missing} ${f}" ;;
        esac
    done
    if [ -n "${missing}" ]; then
        model=$(grep -m1 '^model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- || true)
        cat >&2 <<EOF
solstice-noble-avx2: this CPU lacks${missing}.
  CPU seen by the container:${model:- unknown}
  The image is compiled for x86-64-v3 (AVX2 + FMA, Intel Haswell / AMD Zen 1
  or later) and would crash with "Illegal instruction".
  AVX2 missing: check the Proxmox CPU type. In a Proxmox VE guest, set the
  VM's CPU type to "host" (or at least "x86-64-v3"); the default
  x86-64-v2-AES hides AVX2. See solstice-build/README-avx2.md. Otherwise use
  the solstice-noble image. Set SOLSTICE_SKIP_CPU_CHECK=1 to run anyway.
EOF
        exit 132
    fi
fi

if [ $# -eq 0 ]; then
    set -- bash
fi
exec "$@"
