#!/bin/sh
# Run in the pinned Star-Build checkout, after configure-forks.sh.
# Build Embree 4 and oneTBB from source instead of downloading Meso-Star's
# precompiled Embree, and raise Embree's highest kernel ISA.
#
#   EMBREE_ISA  highest Embree kernel ISA: SSE2, SSE4.2, AVX, AVX2 or AVX512
#               (the EMBREE_MAX_ISA values accepted by Embree 4.4.0).
#
# Every substitution is checked first: if the pinned Star-Build changes and a
# target line disappears, the build stops here instead of silently keeping the
# upstream setting.
set -eu

: "${EMBREE_ISA:=AVX2}"

case "${EMBREE_ISA}" in
    SSE2|SSE4.2|AVX|AVX2|AVX512) ;;
    *)
        echo "configure-avx2.sh: EMBREE_ISA=${EMBREE_ISA} is not one of SSE2 SSE4.2 AVX AVX2 AVX512" >&2
        exit 1 ;;
esac

# replace FILE PATTERN SED-EXPRESSION: fail unless PATTERN matches exactly once.
replace() {
    file=$1
    pattern=$2
    expr=$3
    count=$(grep -c -e "${pattern}" "${file}" || true)
    if [ "${count}" -ne 1 ]; then
        echo "configure-avx2.sh: expected one line matching '${pattern}' in ${file}, found ${count}" >&2
        exit 1
    fi
    sed -i -e "${expr}" "${file}"
}

# 1. Compile Embree 4.4.0 and oneTBB 2022.2.0-rc1 from source (recipes
#    src/sci-libs/embree4.mk.in and src/sys-libs/tbb.mk.in).
replace config.mk '^EMBREE_BINDIST = 1$' 's/^EMBREE_BINDIST = 1$/EMBREE_BINDIST = 0/'

# 2. Star-Build caps Embree at AVX. With AVX2, Embree builds SSE2, SSE4.2, AVX
#    and AVX2 kernels and selects the best one at run time.
replace src/sci-libs/embree4.mk.in '^ -DEMBREE_MAX_ISA=AVX\\$' \
    "s/^ -DEMBREE_MAX_ISA=AVX\\\\\$/ -DEMBREE_MAX_ISA=${EMBREE_ISA}\\\\/"

# Check the results: each line must now hold the requested value.
grep -q "^EMBREE_BINDIST = 0$" config.mk
grep -q "^ -DEMBREE_MAX_ISA=${EMBREE_ISA}\\\\$" src/sci-libs/embree4.mk.in
echo "configure-avx2.sh: EMBREE_BINDIST=0, EMBREE_MAX_ISA=${EMBREE_ISA}"
