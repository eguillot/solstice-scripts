#!/bin/sh
# Prove that the installed Star libraries and programs were compiled with
# CPU_FLAGS (and LTO when USE_LTO=1). Reads the .GCC.command.line section that
# -frecord-gcc-switches leaves in each ELF file (it survives "-s").
#
#   verify-flags.sh PREFIX
#
# Fails if an ELF file under PREFIX/lib or PREFIX/bin, other than Embree,
# oneTBB and Clipper2 (CMake projects with their own flags), lacks the section, or
# if any compilation unit recorded there misses one of the CPU_FLAGS.
set -eu

prefix=${1:?usage: verify-flags.sh PREFIX}
: "${CPU_FLAGS:=-O3 -march=x86-64-v3}"
: "${USE_LTO:=0}"

status=0
checked=""
for f in "${prefix}"/lib/*.so* "${prefix}"/bin/*; do
    [ -f "${f}" ] && [ ! -L "${f}" ] || continue
    head -c 4 "${f}" | grep -q 'ELF' || continue
    base=${f##*/}
    case "${base}" in
        libembree*|libtbb*|libClipper2*) continue ;;
    esac
    units=$(readelf -p .GCC.command.line "${f}" 2>/dev/null \
        | sed -n 's/^ *\[ *[0-9a-f]*\]  *//p' | grep '^GNU ' || true)
    if [ -z "${units}" ]; then
        echo "verify-flags: ${base}: no .GCC.command.line section" >&2
        status=1
        continue
    fi
    for flag in ${CPU_FLAGS}; do
        missing=$(printf '%s\n' "${units}" | grep -v -e " ${flag}\( \|$\)" || true)
        if [ -n "${missing}" ]; then
            echo "verify-flags: ${base}: unit without ${flag}: ${missing}" >&2
            status=1
        fi
    done
    if [ "${USE_LTO}" = 1 ] && ! printf '%s\n' "${units}" | grep -q '^GNU GIMPLE'; then
        echo "verify-flags: ${base}: USE_LTO=1 but no link-time (GNU GIMPLE) unit" >&2
        status=1
    fi
    n=$(printf '%s\n' "${units}" | wc -l)
    printf 'verify-flags: %-24s %3d distinct command lines, all with: %s\n' \
        "${base}" "${n}" "${CPU_FLAGS}"
    checked="${checked} ${base}"
done

# The libraries that carry the ray-tracing and Monte-Carlo hot paths must
# have been seen; an empty glob must not pass as success.
for required in librsys.so libs3d.so libstar-sp.so libssol.so libsanim.so solstice; do
    case " ${checked} " in
        *" ${required}"*) ;;
        *) echo "verify-flags: ${required} was not checked" >&2; status=1 ;;
    esac
done

[ "${status}" -eq 0 ] && echo "verify-flags: OK"
exit "${status}"
